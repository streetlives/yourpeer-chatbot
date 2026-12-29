"""The redactor container keeps its own copy of place and service names.

If this fails, add the missing names to presidio-service/redactor/known_terms.txt.
Otherwise the redactor may mask them as people.
"""

from pathlib import Path

from app.rag.query_executor import NEIGHBORHOOD_CENTERS, NYC_LOCATION_ALIASES
from app.services.slot_extraction_regex import (
    _KNOWN_LOCATIONS,
    _KNOWN_ORG_ABBREVIATIONS,
    _KNOWN_ORGS,
)

TERMS = Path(__file__).parents[2] / "presidio-service" / "redactor" / "known_terms.txt"


def test_redactor_knows_every_chatbot_place_and_service():
    known = set(TERMS.read_text("utf-8").splitlines())
    live = {
        name.lower()
        for group in (_KNOWN_LOCATIONS, _KNOWN_ORGS, _KNOWN_ORGS.values(),
                      _KNOWN_ORG_ABBREVIATIONS, NEIGHBORHOOD_CENTERS, NYC_LOCATION_ALIASES)
        for name in group
    }
    assert live, "chatbot lists are empty"
    assert not live - known, f"add to {TERMS.name}: {sorted(live - known)}"
