import logging

import pytest
from fastapi.testclient import TestClient

from redactor import main
from tests.report import check, load


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c


@pytest.mark.parametrize("case", load(), ids=lambda c: c["text"][:40])
def test_synthetic_case(client, case):
    redacted = client.post("/redact", json={"text": case["text"]}).json()["texts"]["saved"]
    assert check(case, redacted) == ([], [])
    fixed = [v for v in case.get("missed", []) if v not in redacted]
    assert not fixed, f"now masked, so remove from 'missed' in cases.json: {fixed}"
    readable = [w for w in case.get("hidden", []) if w in redacted]
    assert not readable, f"now kept, so remove from 'hidden' in cases.json: {readable}"


@pytest.mark.parametrize("text,label", [
    ("ssn 219-09-9999", "SSN"),
    ("passport C01234567", "ID_NUMBER"),
    ("routing 021000021", "ACCOUNT"),
    ("card 4111 1111 1111 1111", "CREDIT_CARD"),
    ("call 212-555-0147", "PHONE"),
    ("a@example.com", "EMAIL"),
    ("ip 192.168.1.20", "IP_ADDRESS"),
    ("https://example.com/me", "URL"),
    ("born 04/12/2001", "DOB"),
    ("my name is Maria", "NAME"),
])
def test_label_and_position(client, text, label):
    body = client.post("/redact", json={"text": text}).json()
    assert [d["type"] for d in body["detections"]] == [label]
    d = body["detections"][0]
    assert body["texts"]["ai"] == f"{text[:d['start']]}[{label}]{text[d['end']:]}"


def test_redaction_makes_no_network_calls(client, monkeypatch):
    calls = []
    monkeypatch.setattr("socket.getaddrinfo", lambda *a, **k: calls.append(a) or [])
    for case in load():
        main.app.state.redactor.redact(case["text"])
    assert calls == []


def test_message_is_not_logged(client, caplog):
    with caplog.at_level(logging.DEBUG):
        client.post("/redact", json={"text": "zebra, my ssn is 219-09-9999"})
    assert "'SSN': 1" in caplog.text
    assert "zebra" not in caplog.text and "219-09" not in caplog.text


@pytest.mark.parametrize("body", [{"text": "zebra" * 1001}, {"txt": "zebra"}, {"text": ["zebra"]}])
def test_invalid_request_does_not_echo_message(client, body):
    reply = client.post("/redact", json=body)
    assert reply.status_code == 422
    assert "zebra" not in reply.text


def test_failure_does_not_expose_message(client, caplog, monkeypatch):
    def boom(text):
        raise ValueError(text)

    monkeypatch.setattr(main.app.state.redactor, "redact", boom)
    reply = client.post("/redact", json={"text": "zebra"})
    assert reply.status_code == 500
    assert "zebra" not in reply.text + caplog.text


def test_ready_when_masking_works(client):
    reply = client.get("/ready")
    assert (reply.status_code, reply.json()) == (200, {"status": "ready"})


def _raise(text, keep):
    raise ValueError(text)


@pytest.mark.parametrize("broken", [
    _raise,
    lambda text, keep: ({"ready": text}, []),
    # The English sample is masked and the Spanish one isn't.
    lambda text, keep: ({"ready": main.READY_CHECKS[text] if text.startswith("My") else text}, []),
], ids=["error", "nothing masked", "one language"])
def test_not_ready_when_masking_fails(client, caplog, monkeypatch, broken):
    monkeypatch.setattr(main.app.state.redactor, "redact", broken)
    reply = client.get("/ready")
    assert (reply.status_code, reply.json()) == (503, {"status": "not ready"})
    assert "not ready" in caplog.text
    assert "Lopez" not in caplog.text and "212-555" not in caplog.text
    # The process still responds, so it shouldn't be restarted for this.
    assert client.get("/health").status_code == 200
