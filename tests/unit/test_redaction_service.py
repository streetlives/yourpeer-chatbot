"""The redactor container may be off, watched, or in charge. Chats must work in every case."""

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from app.privacy import redaction_service as rs
from app.services import audit_log
from app.services.chatbot import generate_reply
from app.services.chatbot.pipeline import _redact_with_safety_warning

TEXT = "maria here, call 212-555-0147"


@pytest.fixture
def container(monkeypatch):
    """Stand in for the container. Set .reply to a function returning an httpx.Response."""
    class Fake:
        calls = 0
        reply = staticmethod(lambda request: httpx.Response(200, json={
            "texts": dict.fromkeys(("ai", "saved"), "[NAME] here, call [PHONE]"),
            "detections": [{"type": "NAME", "start": 0, "end": 5},
                           {"type": "PHONE", "start": 17, "end": 29}],
        }))

    def handle(request):
        Fake.calls += 1
        return Fake.reply(request)

    monkeypatch.setattr(rs, "_client", httpx.Client(transport=httpx.MockTransport(handle)))
    monkeypatch.setattr(rs, "_skip_until", 0.0)
    monkeypatch.setattr(rs, "_pool", ThreadPoolExecutor(max_workers=4))
    rs._current.set(None)
    monkeypatch.setenv("REDACTOR_URL", "http://redactor:8080")
    monkeypatch.setenv("REDACTOR_MODE", "on")
    return Fake


def finish_background_work():
    rs._pool.shutdown(wait=True)


def broken(request):
    raise httpx.ConnectTimeout("zebra secret text")


def test_off_never_calls_the_container(container, monkeypatch):
    monkeypatch.delenv("REDACTOR_MODE")
    assert rs.redact(TEXT)[0] == "maria here, call [PHONE]"
    assert container.calls == 0


def test_on_uses_the_container_and_keeps_the_phone_warning(container):
    masked, warning, found = _redact_with_safety_warning(TEXT)
    assert masked == "[NAME] here, call [PHONE]"
    assert "phone number" in warning
    assert {d.pii_type for d in found} == {"name", "phone"}


def test_on_leaves_masking_to_the_container(container):
    """The built-in rules are only a backup, so the container's answer stands."""
    container.reply = staticmethod(
        lambda request: httpx.Response(200, json={
            "texts": {"ai": TEXT, "saved": TEXT}, "detections": []})
    )
    assert rs.redact(TEXT) == (TEXT, [])


def test_the_ai_and_the_saved_record_each_get_their_own_text(container):
    container.reply = staticmethod(lambda request: httpx.Response(200, json={
        "texts": {"ai": "[NAME] for the ai", "saved": "[NAME] for the record"},
        "detections": [],
    }))
    for_ai, _ = rs.redact(TEXT)
    assert for_ai == "[NAME] for the ai"
    assert rs.mask_for_storage(for_ai) == "[NAME] for the record"
    assert container.calls == 1


def test_shadow_changes_nothing_and_logs_only_types(container, monkeypatch, caplog):
    monkeypatch.setenv("REDACTOR_MODE", "shadow")
    with caplog.at_level(logging.INFO):
        assert rs.redact(TEXT)[0] == "maria here, call [PHONE]"
        finish_background_work()
    assert "container only {'name': 1}" in caplog.text
    assert "maria" not in caplog.text and "0147" not in caplog.text


@pytest.mark.parametrize("reply", [
    broken,
    lambda request: httpx.Response(500, json={"error": "redaction failed"}),
    lambda request: httpx.Response(200, json={"unexpected": True}),
])
def test_failure_keeps_the_chat_going_but_saves_no_message(container, caplog, reply):
    container.reply = staticmethod(reply)
    assert rs.redact(TEXT)[0] == "maria here, call [PHONE]"
    assert rs.mask_for_storage(TEXT) == rs.NOT_SAVED
    assert "zebra" not in caplog.text and "maria" not in caplog.text


def test_after_a_failure_the_next_messages_do_not_wait(container):
    container.reply = staticmethod(broken)
    rs.redact(TEXT)
    rs.redact(TEXT)
    assert container.calls == 1


def test_failed_masking_keeps_message_out_of_every_saved_record(container):
    container.reply = staticmethod(broken)
    audit_log.clear_audit_log()
    audit_log.log_conversation_turn("s1", TEXT, "ok")
    audit_log.log_crisis_detected("s1", "safety_concern", TEXT)
    audit_log.log_feedback("s1", "down", comment=TEXT)
    saved = str(audit_log.get_recent_events())
    audit_log.clear_audit_log()
    assert "maria" not in saved and saved.count(rs.NOT_SAVED) == 3


@pytest.fixture
def stuck(container):
    """A container that receives messages but doesn't answer until .release is set."""
    release = threading.Event()
    answer = container.reply

    def wait(request):
        release.wait(timeout=10)
        return answer(request)

    container.reply = staticmethod(wait)
    container.release = release
    yield container
    release.set()


def test_the_whole_call_has_one_time_limit(stuck, monkeypatch):
    # The fake ignores httpx's own timeouts, so only the overall limit can end this call.
    monkeypatch.setattr(rs, "TIMEOUT_SECONDS", 0.05)
    assert rs.redact(TEXT)[0] == "maria here, call [PHONE]"
    assert not stuck.release.is_set()
    assert rs.mask_for_storage(TEXT) == rs.NOT_SAVED


def test_each_message_is_masked_once(container):
    masked, _ = rs.redact(TEXT)
    assert rs.mask_for_storage(masked) == masked
    assert container.calls == 1
    rs.mask_for_storage("a different comment")
    assert container.calls == 2


def test_slow_replies_are_reported_without_the_message(container, monkeypatch, caplog):
    monkeypatch.setattr(rs, "SLOW_SECONDS", -1)
    assert rs.redact(TEXT)[0] == "[NAME] here, call [PHONE]"
    assert "Redactor slow" in caplog.text
    assert "maria" not in caplog.text


def test_shadow_does_not_wait_for_the_container(stuck, monkeypatch):
    monkeypatch.setenv("REDACTOR_MODE", "shadow")
    assert rs.redact(TEXT)[0] == "maria here, call [PHONE]"
    assert not stuck.release.is_set()


def test_crisis_help_does_not_wait_and_the_saved_copy_is_masked_later(stuck, monkeypatch):
    saved = []
    monkeypatch.setattr(audit_log.persistence, "persist_event", lambda e: saved.append(dict(e)))
    audit_log.clear_audit_log()

    reply = generate_reply("maria here, I want to kill myself", session_id="crisis-1")

    assert "988" in reply["response"]
    assert not stuck.release.is_set()
    json.dumps(audit_log.get_recent_events())  # readable by the admin console meanwhile
    assert saved == []

    stuck.release.set()
    finish_background_work()
    recorded = str(audit_log.get_recent_events())
    audit_log.clear_audit_log()
    assert {e["type"] for e in saved} == {"crisis_detected", "conversation_turn"}
    assert {e["user_message"] for e in saved} == {"[NAME] here, call [PHONE]"}
    assert "maria" not in recorded and rs.NOT_SAVED not in recorded
    assert stuck.calls == 2  # the message once, and the bot's reply


def test_crisis_message_is_withheld_if_masking_fails(container):
    container.reply = staticmethod(broken)
    audit_log.clear_audit_log()
    generate_reply("maria here, I want to kill myself", session_id="crisis-2")
    finish_background_work()
    recorded = str(audit_log.get_recent_events())
    audit_log.clear_audit_log()
    assert "maria" not in recorded and rs.NOT_SAVED in recorded


def test_the_first_crisis_check_never_sends_the_raw_message_to_the_ai(monkeypatch):
    seen = []

    def spy(text, skip_llm=False):
        seen.append((text, skip_llm))
        return None

    monkeypatch.setattr("app.services.chatbot.orchestrator.detect_crisis", spy)
    generate_reply("call me at 212-555-0147 about something", session_id="raw-1")
    assert seen
    assert all(skip_llm for text, skip_llm in seen if "0147" in text)


def test_the_saved_bot_reply_is_masked_by_the_container(container, monkeypatch):
    saved = []
    monkeypatch.setattr(audit_log.persistence, "persist_event", lambda e: saved.append(dict(e)))
    generate_reply("hello", session_id="reply-1")
    finish_background_work()
    audit_log.clear_audit_log()
    assert [e["bot_response"] for e in saved] == ["[NAME] here, call [PHONE]"]


def test_a_refused_message_is_not_saved_but_the_container_stays_in_use(container):
    container.reply = staticmethod(lambda request: httpx.Response(422, json={}))
    assert rs.mask_for_storage(TEXT) == rs.NOT_SAVED
    assert rs.mask_for_storage(TEXT) == rs.NOT_SAVED
    assert container.calls == 2
