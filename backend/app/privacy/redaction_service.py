"""Mask chat text, using the redactor container when it is switched on.

REDACTOR_MODE:
  off     built-in rules only (default)
  shadow  built-in rules decide; the container's differences are counted, not applied
  on      the container decides, then the built-in rules check its output

If the container fails, the built-in rules still apply and ``mask_for_storage`` withholds
the message, because it may contain details those rules miss.
"""

import logging
import os
import time
from collections import Counter

import httpx

from app.privacy.pii_redactor import Detection, redact_pii

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 0.5
RETRY_AFTER_SECONDS = 30
NOT_SAVED = "[message not saved: masking was unavailable]"

_client = httpx.Client(timeout=TIMEOUT_SECONDS)
_skip_until = 0.0


def mode() -> str:
    value = os.environ.get("REDACTOR_MODE", "off").lower()
    return value if value in ("shadow", "on") else "off"


def _call_container(text: str):
    """Return (masked text, detections), or None if the container can't be used."""
    global _skip_until
    if time.monotonic() < _skip_until:
        return None
    try:
        reply = _client.post(
            os.environ["REDACTOR_URL"].rstrip("/") + "/redact",
            json={"text": text},
        )
        reply.raise_for_status()
        body = reply.json()
        return body["text"], [
            Detection(d["type"].lower(), d["start"], d["end"]) for d in body["detections"]
        ]
    except Exception as exc:
        # Only the error type: the message or URL could carry chat text.
        logger.error("Redactor unavailable: %s", type(exc).__name__)
        _skip_until = time.monotonic() + RETRY_AFTER_SECONDS
        return None


def _redact_on(text: str):
    """Return (masked text, detections, complete). Incomplete means the container failed."""
    result = _call_container(text)
    if result is None:
        return *redact_pii(text), False
    container_text, found = result
    final, missed = redact_pii(container_text)
    return final, found + missed, True


def redact(text: str):
    """Return (masked text, detections) for the live chat. Never fails with the container."""
    current = mode()
    if current == "on" and text.strip():
        return _redact_on(text)[:2]

    masked, detections = redact_pii(text)
    if current == "shadow" and text.strip():
        result = _call_container(text)
        if result is not None:
            rules = Counter(d.pii_type for d in detections)
            container = Counter(d.pii_type for d in result[1])
            if rules != container:
                logger.info(
                    "Redactor comparison: container only %s, rules only %s",
                    dict(container - rules), dict(rules - container),
                )
    return masked, detections


def mask_for_storage(text):
    """Mask free text before it is saved. Withhold it if masking was incomplete."""
    if not text or mode() != "on":
        return redact_pii(text)[0] if text else text
    masked, _, complete = _redact_on(text)
    return masked if complete else NOT_SAVED
