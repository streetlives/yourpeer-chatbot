"""Mask chat text, using the redactor container when it is switched on.

REDACTOR_MODE:
  off     built-in rules only (default)
  shadow  built-in rules decide; the container's differences are counted in the background
  on      the container decides; the built-in rules are used only if it fails

If the container fails, the message is not saved, because it may contain details the
built-in rules miss.
"""

import logging
import os
import time
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import ContextVar

import httpx

from app.privacy.pii_redactor import Detection, redact_pii

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 0.5       # the most a chat message waits, start to finish
SLOW_SECONDS = 0.25         # answered, but slowly enough to look into
RETRY_AFTER_SECONDS = 30
NOT_SAVED = "[message not saved: masking was unavailable]"

_client = httpx.Client(timeout=TIMEOUT_SECONDS)
_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="redactor")
_skip_until = 0.0

# (text for the AI, what to save) for the message being handled, so each is masked once.
# What to save is a Future while a crisis message is still being masked.
_current: ContextVar[tuple | None] = ContextVar("masked_message", default=None)


def mode() -> str:
    value = os.environ.get("REDACTOR_MODE", "off").lower()
    return value if value in ("shadow", "on") else "off"


def _fetch(text: str):
    started = time.monotonic()
    reply = _client.post(
        os.environ["REDACTOR_URL"].rstrip("/") + "/redact",
        json={"text": text},
    )
    reply.raise_for_status()
    body = reply.json()
    texts = body["texts"]
    result = (texts["ai"], texts["saved"]), [
        Detection(d["type"].lower(), d["start"], d["end"]) for d in body["detections"]
    ]
    took = time.monotonic() - started
    if took > SLOW_SECONDS:
        logger.warning("Redactor slow: %.2f seconds", took)
    return result


def _call_container(text: str, background: bool = False):
    """Return ((text for the AI, text to save), detections), or None if it can't be used."""
    global _skip_until
    if time.monotonic() < _skip_until:
        return None
    try:
        if background:
            return _fetch(text)
        # httpx limits each step separately; this limits the whole call.
        return _pool.submit(_fetch, text).result(timeout=TIMEOUT_SECONDS)
    except Exception as exc:
        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 422:
            logger.warning("Redactor refused a message, probably for its length")
            return None  # the container itself is fine
        # Only the error type: the message or URL could carry chat text.
        logger.error("Redactor unavailable: %s", type(exc).__name__)
        _skip_until = time.monotonic() + RETRY_AFTER_SECONDS
        return None


def _redact_on(text: str, background: bool = False):
    """Return (text for the AI, what to save, detections)."""
    result = _call_container(text, background)
    if result is None:
        masked, detections = redact_pii(text)
        return masked, NOT_SAVED, detections
    (for_ai, to_save), detections = result
    return for_ai, to_save, detections


def _text_to_save(text: str, background: bool = False) -> str:
    return _redact_on(text, background)[1]


def _compare(text: str, detections) -> None:
    result = _call_container(text, background=True)
    if result is None:
        return
    rules = Counter(d.pii_type for d in detections)
    container = Counter(d.pii_type for d in result[1])
    if rules != container:
        logger.info(
            "Redactor comparison: container only %s, rules only %s",
            dict(container - rules), dict(rules - container),
        )


def redact(text: str, urgent: bool = False):
    """Return (masked text, detections) for the live chat. Never fails with the container.

    ``urgent`` is for a message with a crisis phrase. It gets the built-in rules at once,
    and the container masks the saved copy in the background.
    """
    current = mode()
    if current == "on" and text.strip():
        if urgent:
            masked, detections = redact_pii(text)
            _current.set((masked, _pool.submit(_text_to_save, text, True)))
        else:
            masked, to_save, detections = _redact_on(text)
            _current.set((masked, to_save))
        return masked, detections

    masked, detections = redact_pii(text)
    if current == "shadow" and text.strip():
        _pool.submit(_compare, text, detections)
    return masked, detections


def mask_for_storage(text) -> "str | Future | None":
    """Mask free text before it is saved, or withhold it if masking was incomplete.

    Returns a Future for a crisis message that is still being masked.
    """
    if not text or mode() != "on":
        return redact_pii(text)[0] if text else text
    current = _current.get()
    if current is not None and current[0] == text:
        return current[1]
    return _text_to_save(text)


def mask_reply_for_storage(text: str) -> "str | Future":
    """Mask the bot's reply before it is saved. Never delays the reply itself."""
    if not text or mode() != "on":
        return redact_pii(text)[0]
    return _pool.submit(_text_to_save, text, True)
