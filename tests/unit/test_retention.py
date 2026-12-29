"""Records past their limit must disappear, and stay gone after a restart."""

import json
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.privacy import retention
from app.services import access_log, audit_log, handoffs, persistence, session_store

ROOT = Path(__file__).parents[2]


def ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


@pytest.fixture
def db(tmp_path, monkeypatch):
    persistence.close()
    path = tmp_path / "pilot.db"
    monkeypatch.setattr(persistence, "PILOT_DB_PATH", str(path))
    for store in (audit_log.clear_audit_log, access_log.clear, handoffs.clear):
        store()
    yield path
    audit_log.clear_audit_log()
    access_log.clear()
    handoffs.clear()
    persistence.close()


def turn(session_id, days, message="hello", kind="conversation_turn", **extra):
    event = {"type": kind, "timestamp": ago(days), "session_id": session_id,
             "user_message": message, **extra}
    persistence.persist_event(event)


def rows(path, table):
    with sqlite3.connect(path) as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_expired_chat_is_hidden_and_recent_chat_is_kept(db):
    turn("old", retention.SAVED_CHAT_DAYS + 1)
    turn("new", retention.SAVED_CHAT_DAYS - 1)
    audit_log.hydrate_from_db()
    assert audit_log.get_conversation("old") == []
    assert len(audit_log.get_conversation("new")) == 1
    assert [c["session_id"] for c in audit_log.get_conversations_summary()] == ["new"]


def test_chat_expires_while_the_app_is_running(db):
    audit_log.log_conversation_turn("s1", "hello", "hi")
    audit_log._events[0]["timestamp"] = ago(retention.SAVED_CHAT_DAYS)
    assert audit_log.get_recent_events() == []


def test_crisis_limit_covers_the_whole_chat(db, monkeypatch):
    monkeypatch.setattr(retention, "CRISIS_CHAT_DAYS", 90)
    monkeypatch.setenv("RETENTION_DELETE_ENABLED", "true")
    turn("crisis", 30)
    turn("crisis", 30, kind="crisis_detected")
    turn("plain", 30)
    audit_log.hydrate_from_db()
    persistence.purge_expired()
    assert len(audit_log.get_conversation("crisis")) == 2
    assert audit_log.get_conversation("plain") == []
    assert rows(db, "events") == 2


def test_chats_are_only_erased_when_switched_on(db, monkeypatch):
    turn("old", 40, message="zebra words")
    monkeypatch.delenv("RETENTION_DELETE_ENABLED", raising=False)
    persistence.purge_expired()
    assert rows(db, "events") == 1

    monkeypatch.setenv("RETENTION_DELETE_ENABLED", "true")
    persistence.purge_expired()
    assert rows(db, "events") == 0
    persistence.close()
    assert b"zebra" not in db.read_bytes()


def test_erased_searches_and_ai_calls_become_daily_totals(db, monkeypatch):
    monkeypatch.setenv("RETENTION_DELETE_ENABLED", "true")
    turn("a", 20, kind="query_execution", result_count=0)
    turn("b", 20, kind="query_execution", result_count=4)
    persistence.persist_llm_call(
        {"timestamp": ago(20), "session_id": "a", "input_tokens": 100, "output_tokens": 7}
    )
    persistence.purge_expired()
    persistence.purge_expired()  # a second run must not count twice
    totals = {t["name"]: t["total"] for t in persistence.load_daily_totals()}
    assert totals == {"searches": 2, "searches_without_results": 1, "ai_calls": 1,
                      "ai_input_tokens": 100, "ai_output_tokens": 7}
    assert rows(db, "llm_calls") == 0


def test_old_location_rating_stays_without_comment_or_chat_id(db, monkeypatch):
    monkeypatch.setenv("RETENTION_DELETE_ENABLED", "true")
    turn("s1", 20, kind="location_feedback", ratings={"safety": False}, comment="zebra")
    audit_log.hydrate_from_db()
    persistence.purge_expired()
    with sqlite3.connect(db) as conn:
        session_id, data = conn.execute("SELECT session_id, data FROM events").fetchone()
    for event in (audit_log.get_recent_events()[0], json.loads(data)):
        assert event["ratings"] == {"safety": False}
        assert not event.get("comment") and event["session_id"] == ""
    assert session_id == ""


def test_restart_does_not_extend_an_idle_chat(db, monkeypatch):
    limit, now = session_store.SESSION_TTL_SECONDS, 1_800_000_000.0
    monkeypatch.setattr(time, "time", lambda: now)
    persistence.persist_session("idle", {"a": 1}, now - limit - 1)
    persistence.persist_session("active", {"a": 1}, now - limit + 60)
    session_store.hydrate_from_db()
    assert not session_store.session_exists("idle")
    assert session_store.session_exists("active")
    persistence.purge_expired()
    assert rows(db, "sessions") == 1


def test_undated_record_counts_as_expired():
    assert retention.is_expired("", 14)
    assert retention.is_expired(None, 14)


def test_browser_uses_the_same_limits():
    text = (ROOT / "frontend-next/src/lib/retention.ts").read_text()
    values = {k: int(v) for k, v in re.findall(r"export const (\w+) = (\d+)", text)}
    assert values == {
        "ACTIVE_CHAT_MINUTES": retention.ACTIVE_CHAT_MINUTES,
        "HANDOFF_DAYS": retention.HANDOFF_DAYS,
    }


def test_retention_doc_lists_every_period():
    doc = (ROOT / "docs/design/DATA_RETENTION.md").read_text()
    periods = {k: v for k, v in vars(retention).items() if k.endswith(("_DAYS", "_MINUTES"))}
    missing = [k for k, v in periods.items() if not re.search(rf"`{k}` \| {v} ", doc)]
    assert not missing, f"update docs/design/DATA_RETENTION.md: {missing}"
