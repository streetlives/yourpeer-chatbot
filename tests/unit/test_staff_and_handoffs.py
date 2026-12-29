"""Named staff sign-in, access records, and contact requests to peer navigators."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.privacy import retention
from app.services import access_log, audit_log, handoffs, persistence, staff
from app.services.session_store import clear_session, save_session_slots
from app.services.session_token import generate_session_id

KEY = {"Authorization": "Bearer test-key"}
ACCOUNTS = {
    "ada": {"role": "admin", "password": staff.hash_password("ada-test-password")},
    "nia": {"role": "navigator", "password": staff.hash_password("nia-test-password")},
    "noa": {"role": "navigator", "password": staff.hash_password("noa-test-password")},
}
client = TestClient(app)


@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    persistence.close()
    monkeypatch.setattr(persistence, "PILOT_DB_PATH", str(tmp_path / "pilot.db"))
    monkeypatch.setenv("ADMIN_API_KEY", "test-key")
    monkeypatch.setenv("STAFF_ACCOUNTS", json.dumps(ACCOUNTS))
    monkeypatch.setenv("HANDOFF_ENABLED", "true")
    access_log.clear()
    handoffs.clear()
    yield
    access_log.clear()
    handoffs.clear()
    persistence.close()


def signed_in(name):
    reply = client.post("/admin/api/staff/login", headers=KEY,
                        json={"username": name, "password": f"{name}-test-password"})
    assert reply.status_code == 200
    return TestClient(app, headers={**KEY, "X-Staff-Token": reply.json()["token"]})


@pytest.fixture
def session():
    sid = generate_session_id()
    save_session_slots(sid, {
        "service_type": "shelter", "location": "Queens", "age": 22, "_gender": "female",
        "_populations": ["lgbtq"],
    })
    yield sid
    clear_session(sid)


def ask(sid, **extra):
    body = {"session_id": sid, "consent": True, "contact": "212-555-0147", "name": "Test Person"}
    return client.post("/chat/handoff", json={**body, **extra})


# --- sign-in ---

@pytest.mark.parametrize("username,password", [
    ("ada", "wrong"), ("nobody", "ada-test-password"), ("", "test-key"),
])
def test_wrong_sign_in_is_refused(username, password):
    reply = client.post("/admin/api/staff/login", headers=KEY,
                        json={"username": username, "password": password})
    assert reply.status_code == 401


def test_key_alone_cannot_open_chats_once_staff_accounts_exist():
    assert client.get("/admin/api/conversations", headers=KEY).status_code == 401
    assert signed_in("ada").get("/admin/api/conversations").status_code == 200


def test_sign_in_still_needs_the_server_key():
    body = {"username": "ada", "password": "ada-test-password"}
    assert client.post("/admin/api/staff/login", json=body).status_code == 401


def test_changed_expired_or_removed_accounts_lose_access(monkeypatch):
    token = staff.make_token("ada")
    assert staff.read_token(token) == "ada"
    assert staff.read_token(token[:-1] + ("0" if token[-1] != "0" else "1")) is None
    assert staff.read_token(staff.make_token("ada", now=1)) is None
    changed = {**ACCOUNTS, "ada": {**ACCOUNTS["ada"], "password": staff.hash_password("another")}}
    monkeypatch.setenv("STAFF_ACCOUNTS", json.dumps(changed))
    assert staff.read_token(token) is None
    monkeypatch.setenv("STAFF_ACCOUNTS", json.dumps({"nia": ACCOUNTS["nia"]}))
    assert staff.read_token(token) is None


def test_shared_password_works_until_accounts_exist(monkeypatch):
    monkeypatch.delenv("STAFF_ACCOUNTS")
    assert staff.check_login("", "test-key") == staff.SHARED_ADMIN
    assert staff.check_login("", "wrong") is None
    assert staff.read_token(staff.make_token(staff.SHARED_ADMIN)) == staff.SHARED_ADMIN


@pytest.mark.parametrize("bad", [
    {"x": {"role": "owner", "password": "scrypt$1$2"}},
    {"x": {"role": "admin", "password": "plain"}},
    {staff.SHARED_ADMIN: ACCOUNTS["ada"]},
])
def test_malformed_accounts_stop_startup(monkeypatch, bad):
    monkeypatch.setenv("STAFF_ACCOUNTS", json.dumps(bad))
    with pytest.raises(ValueError):
        staff.accounts()


# --- roles and access records ---

@pytest.mark.parametrize("path", ["conversations", "events", "queries", "stats", "staff/access"])
def test_navigator_can_only_open_handoffs(path):
    nia = signed_in("nia")
    assert nia.get(f"/admin/api/{path}").status_code == 403
    assert nia.get("/admin/api/handoffs").status_code == 200


def test_opening_a_chat_is_recorded_once_without_its_text_or_live_token():
    audit_log.clear_audit_log()
    audit_log.log_conversation_turn("abc-123.signature", "zebra words", "ok")
    ada = signed_in("ada")
    for _ in range(2):
        ada.get("/admin/api/conversations/abc-123.signature")
    audit_log.clear_audit_log()
    entries = ada.get("/admin/api/staff/access").json()
    assert [(e["staff"], e["path"]) for e in entries] == [
        ("ada", "/admin/api/conversations/abc-123")]
    access_log.hydrate_from_db()
    assert access_log.recent() == entries


# --- handoffs ---

@pytest.mark.parametrize("missing", ["HANDOFF_ENABLED", "STAFF_ACCOUNTS"])
def test_no_form_is_offered_without_someone_to_answer(session, monkeypatch, missing):
    monkeypatch.delenv(missing)
    assert ask(session).status_code == 404
    assert not handoffs.enabled()


def test_chat_offers_the_form_when_someone_asks_for_a_person(session, monkeypatch):
    say = {"session_id": session, "message": "connect with peer navigator"}
    on = client.post("/chat/", json=say).json()
    assert on["handoff_offered"] and "form below" in on["response"] and "988" in on["response"]
    monkeypatch.delenv("HANDOFF_ENABLED")
    off = client.post("/chat/", json=say).json()
    assert not off["handoff_offered"] and "form below" not in off["response"]


def test_nothing_is_shared_without_agreement(session):
    assert ask(session, consent=False).status_code == 422
    assert handoffs.list_for("nia") == []


def test_only_the_navigator_who_takes_the_case_sees_contact_details(session):
    assert ask(session, share_background=True).status_code == 200
    nia, noa, ada = signed_in("nia"), signed_in("noa"), signed_in("ada")
    waiting = nia.get("/admin/api/handoffs").json()[0]
    assert waiting["need"] == "shelter" and waiting["location"] == "Queens"
    assert waiting["age"] == 22 and waiting["gender"] == "female"
    url = f"/admin/api/handoffs/{waiting['id']}"

    taken = nia.post(f"{url}/claim").json()
    assert taken["contact"] == "212-555-0147" and taken["name"] == "Test Person"
    assert taken["background"] == ["lgbtq"]
    assert noa.post(f"{url}/claim").status_code == 409
    assert noa.post(f"{url}/close").status_code == 409
    for other in (noa, ada):
        text = other.get("/admin/api/handoffs").text
        assert "0147" not in text and "Test Person" not in text and "lgbtq" not in text


def test_background_is_left_out_unless_agreed(session):
    ask(session)
    handoff = handoffs.claim(handoffs.list_for("nia")[0]["id"], "nia")
    assert handoff["background"] == []


def test_closing_deletes_contact_details_from_disk(session):
    ask(session)
    key = handoffs.list_for("nia")[0]["id"]
    handoffs.claim(key, "nia")
    assert handoffs.close(key, "nia")["status"] == "closed"
    folder = Path(persistence.PILOT_DB_PATH).parent
    assert not any(b"0147" in f.read_bytes() for f in folder.iterdir())


def test_orientation_is_not_shown_as_gender_without_agreement(session):
    save_session_slots(session, {"service_type": "shelter", "_gender": "lgbtq"})
    ask(session)
    waiting = handoffs.list_for("nia")[0]
    assert "lgbtq" not in str(waiting) and waiting["gender"] is None
    assert "lgbtq" not in str(handoffs.claim(waiting["id"], "nia"))
    ask(session, share_background=True)
    assert "lgbtq" in str(persistence.load_handoffs())


def test_admin_can_return_an_absent_navigators_case(session):
    ask(session)
    key = handoffs.list_for("nia")[0]["id"]
    handoffs.claim(key, "nia")
    with pytest.raises(handoffs.HandoffError):
        handoffs.release(key, "noa")
    assert handoffs.release(key, "ada")["status"] == "open"


def test_sending_the_form_again_corrects_the_request(session):
    ask(session)
    ask(session, contact="new@example.com")
    assert len(handoffs.list_for("nia")) == 1
    key = handoffs.list_for("nia")[0]["id"]
    assert handoffs.claim(key, "nia")["contact"] == "new@example.com"


def test_handoff_survives_a_restart_then_expires(session, monkeypatch):
    ask(session)
    handoffs.hydrate_from_db()
    assert len(handoffs.list_for("nia")) == 1
    monkeypatch.setattr(retention, "HANDOFF_DAYS", 0)
    monkeypatch.setattr(handoffs, "HANDOFF_DAYS", 0)
    assert handoffs.list_for("nia") == []
    persistence.purge_expired()
    assert persistence.load_handoffs() == []


def test_contact_details_never_reach_the_transcript(session):
    audit_log.clear_audit_log()
    ask(session)
    saved = str(audit_log.get_recent_events())
    audit_log.clear_audit_log()
    assert "0147" not in saved and "Test Person" not in saved
