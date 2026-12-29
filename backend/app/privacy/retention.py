"""How long chatbot data is kept. Change the numbers here; nothing else needs editing.

These are proposed values awaiting Streetlives' confirmation (December 2026).
See docs/design/DATA_RETENTION.md for the reason behind each one.
"""

import os
from datetime import datetime, timedelta, timezone

# --- Enforced by this app ---
ACTIVE_CHAT_MINUTES = 30    # after the last message; the browser copy uses the same limit
SAVED_CHAT_DAYS = 14        # masked transcripts in the admin console
CRISIS_CHAT_DAYS = 14       # every record of a chat where a crisis was detected
FEEDBACK_DAYS = 14          # then only anonymous yes/no location ratings remain
SEARCH_DAYS = 14            # individual searches; daily totals are kept
AI_CALL_DAYS = 14           # AI usage records; daily totals are kept
HANDOFF_DAYS = 14           # from the start of the handoff
STAFF_ACCESS_DAYS = 365     # who opened which chat; never holds chat text
DELETE_CONTACT_WHEN_HANDOFF_CLOSES = True

# --- Set outside this app (hosting, AI provider). Recorded here for reference. ---
SERVER_LOG_DAYS = 14
BACKUP_DAYS = 7
AI_PROVIDER_DAYS = 30

PURGE_INTERVAL_SECONDS = 60 * 60


def delete_expired_records() -> bool:
    """Whether expired chats, searches and AI records are erased from the database.

    Expired records are always hidden. Erasing cannot be undone and also covers
    records saved before these limits existed, so it is switched on per deployment.
    """
    return os.environ.get("RETENTION_DELETE_ENABLED", "").lower() == "true"


def days_for(event_type: str, crisis_chat: bool = False) -> int:
    if crisis_chat or event_type == "crisis_detected":
        return CRISIS_CHAT_DAYS
    if event_type in ("feedback", "location_feedback"):
        return FEEDBACK_DAYS
    if event_type == "query_execution":
        return SEARCH_DAYS
    return SAVED_CHAT_DAYS


def is_expired(timestamp: str, days: int, now: datetime | None = None) -> bool:
    """True once ``days`` have passed. A record with no usable date counts as expired."""
    try:
        created = datetime.fromisoformat(timestamp)
    except (TypeError, ValueError):
        return True
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return (now or datetime.now(timezone.utc)) - created >= timedelta(days=days)
