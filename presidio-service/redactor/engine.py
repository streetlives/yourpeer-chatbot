"""Mask personal details with Presidio's own detectors. There are no custom detection rules here."""

import re
from pathlib import Path

import tldextract
from presidio_analyzer import AnalyzerEngine, RecognizerRegistry
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_analyzer.predefined_recognizers import (
    AbaRoutingRecognizer,
    CreditCardRecognizer,
    CryptoRecognizer,
    DateRecognizer,
    EmailRecognizer,
    IbanRecognizer,
    IpRecognizer,
    PhoneRecognizer,
    SpacyRecognizer,
    UrlRecognizer,
    UsBankRecognizer,
    UsHealthInsuranceMemberIdRecognizer,
    UsItinRecognizer,
    UsLicenseRecognizer,
    UsMbiRecognizer,
    UsPassportRecognizer,
    UsSsnRecognizer,
)

# Presidio's email check downloads a domain list on first use. Use the copy in the package,
# because the service has no internet access.
tldextract.extract = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)

# Each detector and the label it leaves behind.
DETECTORS = [
    (PhoneRecognizer, "PHONE"),
    (EmailRecognizer, "EMAIL"),
    (UrlRecognizer, "URL"),
    (IpRecognizer, "IP_ADDRESS"),
    (UsSsnRecognizer, "SSN"),
    (UsItinRecognizer, "ID_NUMBER"),
    (UsPassportRecognizer, "ID_NUMBER"),
    (UsLicenseRecognizer, "ID_NUMBER"),
    (UsMbiRecognizer, "ID_NUMBER"),
    (UsHealthInsuranceMemberIdRecognizer, "ID_NUMBER"),
    (CreditCardRecognizer, "CREDIT_CARD"),
    (UsBankRecognizer, "ACCOUNT"),
    (AbaRoutingRecognizer, "ACCOUNT"),
    (IbanRecognizer, "ACCOUNT"),
    (CryptoRecognizer, "ACCOUNT"),
    (DateRecognizer, "DOB"),
]
MIN_SCORE = 0.3
_MODELS = [
    {"lang_code": "en", "model_name": "en_core_web_lg"},
    {"lang_code": "es", "model_name": "es_core_news_md"},
]
_SPANISH = re.compile(
    r"\b(?:hola|soy|estoy|tengo|necesito|busco|quiero|quisiera|llamo|nombre|donde|d[oó]nde|para|comida|ropa"
    r"|refugio|albergue|ayuda|mi|mis|una|el|los|las|en|con|por|y|vivo|gracias|puedo|hay|cerca)\b",
    re.IGNORECASE,
)


def _never_masked():
    """Places, services and identity words, for Presidio's allow list."""
    lines = (Path(__file__).parent / "known_terms.txt").read_text("utf-8").splitlines()
    terms = [line.strip() for line in lines if line.strip() and not line.startswith("#")]
    return [r"^\s*(?:" + "|".join(re.escape(t) for t in terms) + r")\s*$"]


class Redactor:
    def __init__(self):
        nlp = NlpEngineProvider(
            nlp_configuration={"nlp_engine_name": "spacy", "models": _MODELS}
        ).create_engine()
        registry = RecognizerRegistry(supported_languages=["en", "es"])
        self._labels = {"PERSON": "NAME"}
        for language in ("en", "es"):
            # Names only. The model also marks boroughs, ages, "tonight" and ethnicity,
            # which must stay readable.
            registry.add_recognizer(
                SpacyRecognizer(supported_language=language, supported_entities=["PERSON"])
            )
            for detector, label in DETECTORS:
                options = {"supported_regions": ("US",)} if detector is PhoneRecognizer else {}
                recognizer = detector(supported_language=language, **options)
                registry.add_recognizer(recognizer)
                self._labels.update(dict.fromkeys(recognizer.supported_entities, label))
        self._allow = _never_masked()
        self._analyzer = AnalyzerEngine(
            registry=registry, nlp_engine=nlp, supported_languages=["en", "es"]
        )
        self.redact("warm up")

    def detect(self, text):
        """Return sorted, non-overlapping (start, end, label) spans."""
        results = self._analyzer.analyze(
            text,
            language="es" if len(_SPANISH.findall(text)) >= 2 else "en",
            entities=list(self._labels),
            score_threshold=MIN_SCORE,
            allow_list=self._allow,
            allow_list_match="regex",
        )
        # The surest detector names the type, and names come last because they are the model's
        # guess. An overlap widens the mask, so nothing is left showing.
        found = []
        for r in sorted(results, key=lambda r: (r.entity_type == "PERSON", -r.score, r.start)):
            start, end, label = r.start, r.end, self._labels[r.entity_type]
            for other in [f for f in found if start < f[1] and end > f[0]]:
                found.remove(other)
                start, end, label = min(start, other[0]), max(end, other[1]), other[2]
            found.append((start, end, label))
        return sorted(found)

    def redact(self, text):
        spans = self.detect(text)
        out = text
        for start, end, label in reversed(spans):
            out = f"{out[:start]}[{label}]{out[end:]}"
        return out, spans
