"""Only Presidio's own detectors decide what is private."""

import pytest
import requests

from redactor.engine import Redactor


@pytest.fixture(scope="module")
def engine():
    return Redactor()


def test_every_detector_comes_from_presidio(engine):
    for recognizer in engine._analyzer.registry.recognizers:
        assert type(recognizer).__module__.startswith("presidio_analyzer."), recognizer.name


@pytest.mark.parametrize("text", [
    "I'm Black and trans",
    "Soy mujer, latina y lesbiana",
    "I am Haitian and non-binary",
    "yourpeer.nyc said to come at 10:30",
    "food near 10001 for 5 people, 3 days",
    "is Ali Forney Center open tonight",
])
def test_identity_places_and_ordinary_numbers_stay_readable(engine, text):
    assert engine.redact(text)[0] == text


def test_partly_overlapping_details_leave_nothing_showing(engine):
    masked = engine.redact("write jlo.test@example.com/me?id=9 or https://example.com/jlo?id=9")[0]
    assert "jlo" not in masked and "id=9" not in masked


def test_masking_an_email_needs_no_internet(engine, monkeypatch):
    def offline(*args, **kwargs):
        raise AssertionError("tried to use the internet")

    monkeypatch.setattr(requests.Session, "request", offline)
    monkeypatch.setattr(requests.Session, "get", offline)
    assert engine.redact("jlo@example.co.uk")[0] == "[EMAIL]"
