"""Saved audit events must not hold raw personal details or exact locations."""

import logging
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.services import audit_log, post_results


@pytest.fixture
def saved():
    """Capture each event as it is handed to durable storage."""
    audit_log.clear_audit_log()
    events = []
    with patch.object(audit_log.persistence, "persist_event", events.append):
        yield events
    audit_log.clear_audit_log()


def test_feedback_comment_and_context_are_redacted(saved):
    audit_log.log_feedback(
        "s1", "down", comment="Call me at 212-555-0147",
        context={"note": "email me: a@example.com", "count": 2},
    )
    assert saved[0]["comment"] == "Call me at [PHONE]"
    assert saved[0]["context"] == {"note": "email me: [EMAIL]", "count": 2}


def test_location_feedback_comment_is_redacted(saved):
    audit_log.log_location_feedback(
        "s1", "loc-1", safety=True, comment="My SSN is 219-09-9999",
    )
    assert saved[0]["comment"] == "My SSN is [SSN]"
    assert saved[0]["ratings"] == {"safety": True}


def test_missing_comment_stays_none(saved):
    audit_log.log_feedback("s1", "up")
    assert saved[0]["comment"] is None


def test_query_log_drops_exact_coordinates(saved):
    params = {"city": "Brooklyn", "age": 25, "lat": 40.6782, "lon": -73.9442,
              "radius_meters": 1600}
    audit_log.log_query_execution("s1", "FoodQuery", params, 3, False, 50)
    assert saved[0]["params"] == {"city": "Brooklyn", "age": 25}
    assert params["lat"] == 40.6782  # the caller's search is untouched


def test_classifier_log_omits_message_text(caplog):
    reply = SimpleNamespace(
        content=[SimpleNamespace(text="other")],
        usage=SimpleNamespace(input_tokens=1, output_tokens=1),
    )
    client = MagicMock()
    client.messages.create.return_value = reply
    with patch("app.llm.claude_client.get_client", return_value=client), \
            caplog.at_level(logging.INFO):
        result = post_results._classify_post_results_llm("zebra private words")
    assert result == "other"
    assert "classified message as 'other'" in caplog.text
    assert "zebra" not in caplog.text
