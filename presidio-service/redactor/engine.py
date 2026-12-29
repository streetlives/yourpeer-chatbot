"""Mask personal details with fixed rules plus Presidio."""

from pathlib import Path

import regex
from presidio_analyzer import AnalyzerEngine, RecognizerRegistry
from presidio_analyzer.nlp_engine import NlpEngineProvider

from redactor.rules import IDENTITY, RULES

LABELS = {
    "CREDIT_CARD": "CREDIT_CARD",
    "IBAN_CODE": "ACCOUNT",
    "CRYPTO": "ACCOUNT",
    "IP_ADDRESS": "IP_ADDRESS",
    "PERSON": "NAME",
}
# Asked for by name on purpose. Presidio's NRP entity covers nationality, religion and
# ethnicity, and LOCATION covers boroughs. Both must stay readable. EMAIL_ADDRESS downloads
# a domain list from the internet when first used, so rules.py handles email instead.
ENTITIES = list(LABELS)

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
        analyzed = self._analyzer.analyze(
            text, language=language, entities=ENTITIES, score_threshold=0.4
        )
        model = sorted(
            ((r.start, r.end, LABELS[r.entity_type]) for r in analyzed),
            key=lambda s: (s[2] == "NAME", s[0]),
        )
        found = [s for s in model if s[2] != "NAME"]
        for label, pattern in RULES:
            for m in pattern.finditer(text):
                if label == "NAME" and not self._is_name(text, *m.span(), "en"):
                    continue
                if not _overlaps(m.span(), [s[:2] for s in found]):
                    found.append((*m.span(), label.removeprefix("STATED_")))
        for start, end, label in model:
            if label == "NAME" and self._is_name(text, start, end, language):
                if not _overlaps((start, end), [s[:2] for s in found]):
                    found.append((start, end, label))
        return sorted(found)

    def redact(self, text):
        spans = self.detect(text)
        out = text
        for start, end, label in reversed(spans):
            out = f"{out[:start]}[{label}]{out[end:]}"
        return out, spans
