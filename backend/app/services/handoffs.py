"""Requests to be contacted by a peer navigator.

The name and contact details come from a form, not the chat, so they never reach the
AI or the transcript. Only the navigator who takes the case can see them.
"""

import os
import threading
import uuid
from datetime import datetime, timezone

from app.privacy.retention import (
    DELETE_CONTACT_WHEN_HANDOFF_CLOSES,
    HANDOFF_DAYS,
    is_expired,
)
from app.services import persistence, staff
from app.services.session_store import get_session_slots
from app.services.slot_extraction_regex import NEAR_ME_SENTINEL

_lock = threading.Lock()
_handoffs: dict[str, dict] = {}


class HandoffError(Exception):
    """The handoff is missing, or this person may not do that to it."""


def enabled() -> bool:
    """On only when asked for, named staff exist to answer, and requests survive a restart."""
    return (
        os.environ.get("HANDOFF_ENABLED", "").lower() == "true"
        and persistence.is_enabled()
        and bool(staff.accounts())
    )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _drop_expired() -> None:
    """MUST be called with _lock held."""
    for key in [k for k, h in _handoffs.items() if is_expired(h["created_at"], HANDOFF_DAYS)]:
        del _handoffs[key]


def create(session_id: str, contact: str, name: str = "", share_background: bool = False) -> str:
    slots = get_session_slots(session_id)
    location = slots.get("location")
    gender = slots.get("_gender")
    background = list(slots.get("_populations") or [])
    if gender == "lgbtq":  # the chat keeps this in its gender slot; share it only if agreed
        gender = None
        background.append("lgbtq")
    handoff: dict = {
        "id": str(uuid.uuid4()),
        "session_id": session_id,
        "created_at": _now(),
        "status": "open",
        "assigned_to": None,
        "closed_at": None,
        "need": slots.get("service_type"),
        "location": "near them" if location == NEAR_ME_SENTINEL else location,
        "age": slots.get("age"),
        "gender": gender,
        "urgency": slots.get("urgency"),
        "background": background if share_background else [],
        "name": name,
        "contact": contact,
    }
    with _lock:
        _drop_expired()
        for old in _handoffs.values():
            # Sending the form again corrects a request nobody has taken yet.
            if old["session_id"] == session_id and old["status"] == "open":
                handoff["id"], handoff["created_at"] = old["id"], old["created_at"]
        _handoffs[handoff["id"]] = handoff
        persistence.save_handoff(handoff)
    return handoff["id"]


def _view(handoff: dict, viewer: str) -> dict:
    view = {k: v for k, v in handoff.items() if k != "session_id"}
    if handoff["assigned_to"] != viewer:
        for key in ("name", "contact", "background"):
            view.pop(key)
    return view


def list_for(viewer: str) -> list[dict]:
    with _lock:
        _drop_expired()
        ordered = sorted(_handoffs.values(), key=lambda h: h["created_at"])
        return [_view(h, viewer) for h in ordered]


def _change(handoff_id: str, viewer: str, allowed, changes: dict) -> dict:
    with _lock:
        _drop_expired()
        handoff = _handoffs.get(handoff_id)
        if handoff is None or not allowed(handoff):
            raise HandoffError
        handoff.update(changes)
        persistence.save_handoff(handoff)
        return _view(handoff, viewer)


def claim(handoff_id: str, viewer: str) -> dict:
    return _change(
        handoff_id, viewer,
        lambda h: h["status"] == "open",
        {"status": "claimed", "assigned_to": viewer},
    )


def release(handoff_id: str, viewer: str) -> dict:
    """Return a case to the queue. An admin can do this if a navigator is away."""
    return _change(
        handoff_id, viewer,
        lambda h: h["status"] == "claimed"
        and (h["assigned_to"] == viewer or staff.role_of(viewer) == "admin"),
        {"status": "open", "assigned_to": None},
    )


def close(handoff_id: str, viewer: str) -> dict:
    changes = {"status": "closed", "closed_at": _now()}
    if DELETE_CONTACT_WHEN_HANDOFF_CLOSES:
        changes.update(name="", contact="", background=[])
    closed = _change(
        handoff_id, viewer,
        lambda h: h["status"] == "claimed" and h["assigned_to"] == viewer,
        changes,
    )
    persistence.flush_erased()
    return closed


def purge_expired() -> None:
    with _lock:
        _drop_expired()


def hydrate_from_db() -> None:
    with _lock:
        _handoffs.clear()
        _handoffs.update({h["id"]: h for h in persistence.load_handoffs()})
        _drop_expired()


def clear() -> None:
    with _lock:
        _handoffs.clear()
