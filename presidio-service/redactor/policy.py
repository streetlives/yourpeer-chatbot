"""What must be masked, and what each destination may see.

Presidio finds the details. This file decides what happens to them. The benchmark in
tests/ scores against it, so the rules and the tests can't drift apart.
"""

import re
from pathlib import Path

from presidio_anonymizer.entities import OperatorConfig

# The label each kind of detail leaves behind. Must match the detectors in presidio.yaml.
LABELS = {
    "PERSON": "NAME",
    "PHONE_NUMBER": "PHONE",
    "EMAIL_ADDRESS": "EMAIL",
    "URL": "URL",
    "IP_ADDRESS": "IP_ADDRESS",
    "US_SSN": "SSN",
    "US_SSN_LAST_FOUR": "SSN",
    "US_ITIN": "ID_NUMBER",
    "US_PASSPORT": "ID_NUMBER",
    "US_DRIVER_LICENSE": "ID_NUMBER",
    "US_MBI": "ID_NUMBER",
    "US_HEALTH_INSURANCE_MEMBER_ID": "ID_NUMBER",
    "CREDIT_CARD": "CREDIT_CARD",
    "EBT_CARD": "ACCOUNT",
    "US_BANK_NUMBER": "ACCOUNT",
    "ABA_ROUTING_NUMBER": "ACCOUNT",
    "IBAN_CODE": "ACCOUNT",
    "CRYPTO": "ACCOUNT",
    "BIRTH_DATE": "DOB",
    "HOME_ADDRESS": "ADDRESS",
}
# Never let through. A miss here in the benchmark means the service isn't ready to switch on.
ALWAYS_MASK = {"PHONE", "EMAIL", "URL", "IP_ADDRESS", "SSN", "ID_NUMBER", "CREDIT_CARD", "ACCOUNT"}
# Software can't catch every one of these, so misses are tracked and reduced.
BEST_EFFORT = {"NAME", "ADDRESS", "DOB"}

# Labels each destination gets unmasked. Both are empty: neither one needs any of them.
# Handoffs aren't here because they carry no message text. Contact details come from a form.
KEEP = {
    "ai": set(),     # sent to the AI provider, now or later as chat history
    "saved": set(),  # admin portal, crisis records and comments
}

# Never masked: places, services and words for who someone is. To add one, edit allow_list.txt.
ALLOW_LIST = [
    line.strip()
    for line in (Path(__file__).parent / "allow_list.txt").read_text("utf-8").splitlines()
    if line.strip() and not line.startswith("#")
]
# Presidio's exact match is case-sensitive. This matches a whole detection in any case.
ALLOW_PATTERN = (
    r"^\s*(?:" + "|".join(re.escape(term) for term in ALLOW_LIST)
    # Street names without a house number, such as "Webster Ave". The model reads them as people.
    + r"|[^\d]+\s(?:street|st|avenue|ave|blvd|boulevard|road|rd|place|pl|parkway|pkwy)\.?)\s*$"
)


def operators(destination, keep=KEEP):
    """Presidio's instructions for one destination: keep a detail, or swap in its label."""
    return {
        label: OperatorConfig("keep")
        if label in keep[destination]
        else OperatorConfig("replace", {"new_value": f"[{label}]"})
        for label in ALWAYS_MASK | BEST_EFFORT
    }
