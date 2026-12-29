"""The redactor container may be off, watched, or in charge. Chats must work in every case."""

import logging

import httpx
import pytest

from app.privacy import redaction_service as rs
from app.services import audit_log
from app.services.chatbot.pipeline import _redact_with_safety_warning

TEXT = "maria here, call 212-555-0147"


@pytest.fixture
def container(monkeypatch):
    """Stand in for the container. Set .reply to a function returning an httpx.Response."""
    class Fake:
        calls = 0
        reply = staticmethod(lambda request: httpx.Response(200, json={
            "text": "[NAME] here, call [PHONE]",
            "detections": [{"type": "NAME", "start": 0, "end": 5},
                           {"type": "PHONE", "start": 17, "end": 29}],
        }))

    def handle(request):
        Fake.calls += 1
        return Fake.reply(request)

    monkeypatch.setattr(rs, "_client", httpx.Client(transport=httpx.MockTransport(handle)))
    monkeypatch.setattr(rs, "_skip_until", 0.0)
    monkeypatch.setenv("REDACTOR_URL", "http://redactor:8080")
    monkeypatch.setenv("REDACTOR_MODE", "on")
    return Fake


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


def test_on_still_applies_built_in_rules_to_what_the_container_misses(container):
    container.reply = staticmethod(
        lambda request: httpx.Response(200, json={"text": TEXT, "detections": []})
    )
    assert rs.redact(TEXT)[0] == "maria here, call [PHONE]"


def test_shadow_changes_nothing_and_logs_only_types(container, monkeypatch, caplog):
    monkeypatch.setenv("REDACTOR_MODE", "shadow")
    with caplog.at_level(logging.INFO):
        assert rs.redact(TEXT)[0] == "maria here, call [PHONE]"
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

