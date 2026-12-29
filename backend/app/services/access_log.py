"""Record which staff member opened which chat records. Never stores chat text."""

import re
import threading
from collections import deque
from datetime import datetime, timedelta, timezone

from app.privacy.retention import STAFF_ACCESS_DAYS, is_expired
from app.services import persistence

# Admin pages refresh themselves, so repeat views within this window count once.
REPEAT_VIEW_MINUTES = 5

_CHAT_RECORDS = re.compile(
    r"^/admin/api/(conversations|events|queries|handoffs|locations/feedback-comments)\b"
)
_lock = threading.Lock()
_entries: deque = deque(maxlen=5000)


def record(staff: str, method: str, path: str) -> None:
    if not _CHAT_RECORDS.match(path):
        return
    # A signed session id would let its reader continue the chat. Keep the plain id.
    path = re.sub(r"(/conversations/[^/.]+)\.\w+", r"\1", path)
    now = datetime.now(timezone.utc)
    entry = {"timestamp": now.isoformat(), "staff": staff, "method": method, "path": path}
    with _lock:
        if method == "GET":
            since = (now - timedelta(minutes=REPEAT_VIEW_MINUTES)).isoformat()
            for old in reversed(_entries):
                if old["timestamp"] < since:
                    break
                if (old["staff"], old["method"], old["path"]) == (staff, method, path):
                    return
        _entries.append(entry)
    persistence.save_staff_access(entry)


def recent(limit: int = 200) -> list[dict]:
    with _lock:
        kept = [e for e in _entries if not is_expired(e["timestamp"], STAFF_ACCESS_DAYS)]
    return kept[-limit:][::-1]


def purge_expired() -> None:
    with _lock:
        while _entries and is_expired(_entries[0]["timestamp"], STAFF_ACCESS_DAYS):
            _entries.popleft()


def hydrate_from_db() -> None:
    with _lock:
        _entries.clear()
        _entries.extend(persistence.load_staff_access(_entries.maxlen))


def clear() -> None:
    with _lock:
        _entries.clear()
