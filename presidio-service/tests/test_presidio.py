"""presidio.yaml decides what is found, and policy.py decides who may see it."""

import re

import pytest
import requests
from presidio_analyzer import PatternRecognizer

from redactor import policy
from redactor.engine import Redactor


@pytest.fixture(scope="module")
def engine():
    return Redactor()


def test_the_only_custom_recognizers_are_the_five_we_chose(engine):
    custom = {r.name for r in engine._analyzer.registry.recognizers if type(r) is PatternRecognizer}
    assert custom == {
        "EbtCardRecognizer", "SpacedLicenseRecognizer", "SsnLastFourRecognizer",
        "HomeAddressRecognizer", "BirthDateRecognizer",
    }


@pytest.mark.parametrize("text", [
    "I'm Black and trans",
    "Soy mujer, latina y lesbiana",
    "I am Haitian and non-binary",
    "yourpeer.nyc said to come at 10:30",
    "food near 10001 for 5 people, 3 days",
    "is Ali Forney Center open tonight",
])
def test_identity_places_and_ordinary_numbers_stay_readable(engine, text):
    assert engine.redact(text)[0]["ai"] == text


def test_partly_overlapping_details_leave_nothing_showing(engine):
    masked = engine.redact("write jlo.test@example.com/me?id=9 or https://example.com/jlo?id=9")[0]["ai"]
    assert "jlo" not in masked and "id=9" not in masked


def test_masking_an_email_needs_no_internet(engine, monkeypatch):
    def offline(*args, **kwargs):
        raise AssertionError("tried to use the internet")

    monkeypatch.setattr(requests.Session, "request", offline)
    monkeypatch.setattr(requests.Session, "get", offline)
    assert engine.redact("jlo@example.co.uk")[0]["ai"] == "[EMAIL]"


def test_no_destination_gets_anything_that_must_always_be_masked():
    for kept in policy.KEEP.values():
        assert not kept & policy.ALWAYS_MASK


def test_every_label_has_a_masking_rule():
    assert set(policy.LABELS.values()) <= policy.ALWAYS_MASK | policy.BEST_EFFORT


def test_each_destination_can_keep_different_details(engine):
    texts, found = engine.redact(
        "my name is Maria Lopez, call 212-555-0147", keep={"ai": set(), "saved": {"NAME"}}
    )
    assert texts == {
        "ai": "my name is [NAME], call [PHONE]",
        "saved": "my name is Maria Lopez, call [PHONE]",
    }
    assert [label for _, _, label in found] == ["NAME", "PHONE"]  # kept, but still tracked


@pytest.mark.parametrize("text,masked", [
    ("mi pasaporte es 512345678", "mi pasaporte es [ID_NUMBER]"),
    ("numero de cuenta 000123456789", "numero de cuenta [ACCOUNT]"),
    ("mi medicaid es QR45678T", "mi medicaid es [ID_NUMBER]"),
    ("219097777 is my social", "[SSN] is my social"),
    ("I need help, mi seguro social 219099999", "I need help, mi seguro social [SSN]"),
])
def test_nearby_words_identify_numbers(engine, text, masked):
    assert engine.redact(text)[0]["ai"] == masked


def test_allow_list_matches_in_any_case():
    assert re.match(policy.ALLOW_PATTERN, "bed-stuy", re.IGNORECASE)
    assert not re.match(policy.ALLOW_PATTERN, "Queens Maria", re.IGNORECASE)


def test_a_broken_config_stops_the_service_instead_of_using_presidio_defaults(tmp_path):
    broken = tmp_path / "presidio.yaml"
    broken.write_text("supported_languages: [en\n")
    with pytest.raises(RuntimeError, match="differ"):
        Redactor(config=broken)


@pytest.mark.parametrize("text", [
    "open 9 30 to 17 00", "bus 4567 or 8901", "room 1204, bed 5, since 2019", "10001 or 10453 2024",
    "I waited 12 34 minutes at 125 st",
])
def test_ordinary_numbers_are_not_phone_numbers(engine, text):
    assert engine.redact(text)[0]["ai"] == text


@pytest.mark.parametrize("number,hint", [
    ("6004 8612 3456 7890 123", "EBT card"),
    ("482 913 775", "driver license"),
    ("4471", "last 4 of my social"),
])
def test_custom_numbers_are_masked_only_with_a_hint(engine, number, hint):
    assert number not in engine.redact(f"{hint} {number}")[0]["ai"]
    assert number in engine.redact(f"the code is {number}")[0]["ai"]


@pytest.mark.parametrize("text,masked", [
    ("my tent is behind 1420 Grand Concourse", "my tent is behind [ADDRESS]"),
    ("is the pantry at 1420 Grand Concourse open", "is the pantry at 1420 Grand Concourse open"),
    ("I live near 125th street, 10027", "I live near 125th street, 10027"),
    ("born Feb 11 1990", "born [DOB]"),
    ("court date Feb 11 2027", "court date Feb 11 2027"),
])
def test_homes_and_birth_dates_are_masked_but_places_and_appointments_are_not(engine, text, masked):
    assert engine.redact(text)[0]["ai"] == masked
