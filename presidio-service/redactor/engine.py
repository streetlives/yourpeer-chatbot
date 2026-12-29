"""Mask personal details with Presidio, plus rules for what its own detectors miss."""

from pathlib import Path

import regex
import tldextract
from presidio_analyzer import AnalyzerEngine, RecognizerRegistry
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_analyzer.predefined_recognizers import (
    PhoneRecognizer,
    UsBankRecognizer,
    UsItinRecognizer,
    UsLicenseRecognizer,
    UsPassportRecognizer,
    UsSsnRecognizer,
)

from redactor.rules import CUED, IDENTITY, RULES

# Presidio's email check downloads a domain list on first use. Use the copy in the package,
# because the service has no internet access.
tldextract.extract = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)

LABELS = {
    "PHONE_NUMBER": "PHONE",
    "EMAIL_ADDRESS": "EMAIL",
    "URL": "URL",
    "IP_ADDRESS": "IP_ADDRESS",
    "CREDIT_CARD": "CREDIT_CARD",
    "IBAN_CODE": "ACCOUNT",
    "CRYPTO": "ACCOUNT",
    "US_BANK_NUMBER": "ACCOUNT",
    "US_SSN": "SSN",
    "US_ITIN": "ID_NUMBER",
    "US_PASSPORT": "ID_NUMBER",
    "US_DRIVER_LICENSE": "ID_NUMBER",
    "PERSON": "NAME",
}
# Asked for by name on purpose. Presidio's NRP entity covers nationality, religion and
# ethnicity, LOCATION covers boroughs, and DATE_TIME covers "tonight" and ages. All must
# stay readable. rules.py handles birth dates.
ENTITIES = list(LABELS)
SURE = 0.5  # below this, a rule with a cue word such as "account" names the type better
# Without a link prefix, "need shelter.im scared" looks like a web address.
_REAL_URL = regex.compile(r"^https?://|^www\.|/|\.(?:com|org|net|edu|gov|io|info|app|nyc)$", regex.IGNORECASE)
_OWN_SITE = regex.compile(r"^(?:https?://)?(?:www\.)?yourpeer\.nyc/?$", regex.IGNORECASE)
_SPANISH_CUES = {
    UsSsnRecognizer: ["seguro", "social", "ssn"],
    UsPassportRecognizer: ["pasaporte"],
    UsBankRecognizer: ["cuenta", "banco"],
    UsLicenseRecognizer: ["licencia", "identificación"],
    UsItinRecognizer: ["itin"],
}

_MODELS = [
    {"lang_code": "en", "model_name": "en_core_web_lg"},
    {"lang_code": "es", "model_name": "es_core_news_md"},
]
_SPANISH = regex.compile(
    r"\b(?:hola|soy|estoy|tengo|necesito|busco|quiero|quisiera|llamo|nombre|donde|d[oó]nde|para|comida|ropa"
    r"|refugio|albergue|ayuda|mi|mis|una|el|los|las|en|con|por|y|vivo|gracias|puedo|hay|cerca)\b",
    regex.IGNORECASE,
)
_TERMS = [
    line.strip()
    for line in (Path(__file__).parent / "known_terms.txt").read_text("utf-8").splitlines()
    if line.strip() and not line.startswith("#")
]
_KNOWN = regex.compile(
    r"(?<!\w)(?:" + "|".join(regex.escape(t) for t in sorted(_TERMS, key=len, reverse=True)) + r")(?!\w)",
    regex.IGNORECASE,
)


def _overlaps(span, spans):
    return any(span[0] < end and span[1] > start for start, end in spans)


class Redactor:
    def __init__(self):
        nlp = NlpEngineProvider(
            nlp_configuration={"nlp_engine_name": "spacy", "models": _MODELS}
        ).create_engine()
        registry = RecognizerRegistry(supported_languages=["en", "es"])
        registry.load_predefined_recognizers(languages=["en", "es"], nlp_engine=nlp)
        # The defaults include other countries, whose formats match ordinary numbers.
        registry.remove_recognizer("PhoneRecognizer")
        for language in ("en", "es"):
            registry.add_recognizer(
                PhoneRecognizer(supported_regions=("US",), supported_language=language)
            )
        for recognizer, cues in _SPANISH_CUES.items():
            registry.add_recognizer(recognizer(supported_language="es", context=cues))
        self._analyzer = AnalyzerEngine(
            registry=registry, nlp_engine=nlp, supported_languages=["en", "es"]
        )
        self.redact("warm up")

    def _is_name(self, text, start, end, language):
        """Reject spans that are only places, services or identity words."""
        span = text[start:end]
        if any(ch.isdigit() for ch in span):
            return False
        if language == "es" and any(w[0].islower() for w in span.split()):
            return False
        covered = [m.span() for p in (_KNOWN, IDENTITY) for m in p.finditer(text)]
        rest = [
            i for i in range(start, end)
            if text[i].isalpha() and not any(s <= i < e for s, e in covered)
        ]
        return bool(rest)

    def detect(self, text):
        """Return sorted, non-overlapping (start, end, label) spans."""
        language = "es" if len(_SPANISH.findall(text)) >= 2 else "en"
        sure, unsure, names = [], [], []
        for r in sorted(
            self._analyzer.analyze(text, language=language, entities=ENTITIES, score_threshold=0.4),
            key=lambda r: (-r.score, r.start),
        ):
            span = text[r.start:r.end]
            if r.entity_type == "URL" and (_OWN_SITE.match(span) or not _REAL_URL.search(span)):
                continue
            group = names if r.entity_type == "PERSON" else sure if r.score >= SURE else unsure
            group.append((r.start, r.end, LABELS[r.entity_type]))

        cued, extra = [], []
        for rule in RULES:
            label, pattern = rule
            for m in pattern.finditer(text):
                if label != "NAME" or self._is_name(text, *m.span(), "en"):
                    (cued if rule in CUED else extra).append((*m.span(), label.removeprefix("STATED_")))
        names = [n for n in names if self._is_name(text, *n[:2], language)]

        # Earlier groups name the type. An overlap widens the mask, so nothing is left showing.
        found = []
        for start, end, label in sure + cued + unsure + extra:
            for other in [f for f in found if _overlaps((start, end), [f[:2]])]:
                found.remove(other)
                start, end, label = min(start, other[0]), max(end, other[1]), other[2]
            found.append((start, end, label))
        found += [n for n in names if not _overlaps(n[:2], [f[:2] for f in found])]
        return sorted(found)

    def redact(self, text):
        spans = self.detect(text)
        out = text
        for start, end, label in reversed(spans):
            out = f"{out[:start]}[{label}]{out[end:]}"
        return out, spans
