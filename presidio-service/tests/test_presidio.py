"""Presidio's own detectors do the masking; our rules only fill gaps."""

import pytest
import requests

from redactor import engine as engine_module
from redactor.engine import Redactor


@pytest.fixture(scope="module")
def engine():
    return Redactor()


@pytest.fixture
def presidio_only(engine, monkeypatch):
    """The service with our extra rules removed."""
    monkeypatch.setattr(engine_module, "RULES", [])
    return engine


@pytest.mark.parametrize("text,expected", [
    ("call 212-555-0147", "call [PHONE]"),
    ("write to jlo@example.com", "write to [EMAIL]"),
    ("ssn 219-09-9999", "ssn [SSN]"),
    ("mi seguro social es 219-09-9999", "mi seguro social es [SSN]"),
    ("card 4111 1111 1111 1111", "card [CREDIT_CARD]"),
    ("my ip is 192.168.1.20", "my ip is [IP_ADDRESS]"),
    ("see https://example.com/me", "see [URL]"),
    ("my passport is C01234567", "my passport is [ID_NUMBER]"),
    ("bank account 000123456789", "bank account [ACCOUNT]"),
    ("I'm Maria Lopez", "I'm [NAME]"),
])
def test_presidio_masks_common_details_by_itself(presidio_only, text, expected):
    assert presidio_only.redact(text)[0] == expected


@pytest.mark.parametrize("text", [
    "I need shelter.im scared",
    "need food.in queens",
    "yourpeer.nyc said to come at 10:30",
    "food near 10001 for 5 people, 3 days",
])
def test_ordinary_text_is_not_taken_for_a_link_or_phone(engine, text):
    assert engine.redact(text)[0] == text


def test_partly_overlapping_details_leave_nothing_showing(engine):
    masked = engine.redact("call 123-456-7890 or see facebook.com/jlo.test?id=9")[0]
    assert "7890" not in masked and "jlo" not in masked and "id=9" not in masked


def test_masking_an_email_needs_no_internet(engine, monkeypatch):
    def offline(*args, **kwargs):
        raise AssertionError("tried to use the internet")

    monkeypatch.setattr(requests.Session, "request", offline)
    monkeypatch.setattr(requests.Session, "get", offline)
    assert engine.redact("jlo@example.co.uk")[0] == "[EMAIL]"
