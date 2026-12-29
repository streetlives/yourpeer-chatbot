"""Find personal details with Presidio, then prepare the text each destination may see.

presidio.yaml sets up the detectors and language models. policy.py says what to mask, and for whom.
"""

import re
from pathlib import Path

import tldextract
from presidio_analyzer import AnalyzerEngineProvider
from presidio_anonymizer import AnonymizerEngine
from presidio_anonymizer.entities import RecognizerResult

from redactor.policy import ALLOW_PATTERN, KEEP, LABELS, operators

# Presidio's email check downloads a domain list on first use. Use the copy in the package,
# because the service has no internet access.
tldextract.extract = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)

CONFIG = Path(__file__).parent / "presidio.yaml"
_SPANISH = re.compile(
    r"\b(?:hola|soy|estoy|tengo|necesito|busco|quiero|quisiera|llamo|nombre|donde|d[oó]nde|para|comida|ropa|es"
    r"|refugio|albergue|ayuda|mi|mis|una|el|los|las|en|con|por|y|vivo|gracias|puedo|hay|cerca)\b",
    re.IGNORECASE,
)


class Redactor:
    def __init__(self, config=CONFIG):
        self._analyzer = AnalyzerEngineProvider(analyzer_engine_conf_file=config).create_engine()
        # Presidio quietly uses its defaults if it can't read the file. Stop instead.
        loaded = {e for r in self._analyzer.registry.recognizers for e in r.supported_entities}
        if loaded != set(LABELS):
            raise RuntimeError(f"presidio.yaml and policy.LABELS differ: {sorted(loaded ^ set(LABELS))}")
        self._anonymizer = AnonymizerEngine()
        self.redact("warm up")

    def _analyze(self, text, language, names):
        return self._analyzer.analyze(
            text,
            language=language,
            entities=[e for e in LABELS if names or e != "PERSON"],
            allow_list=[ALLOW_PATTERN],
            allow_list_match="regex",
        )

    def detect(self, text):
        """Return sorted, non-overlapping (start, end, label) spans."""
        # Number formats and hint words are checked in both languages, because people mix them.
        # Names use one model: the wrong one mistakes ordinary words for names.
        names_in = "es" if len(_SPANISH.findall(text)) >= 2 else "en"
        results = [
            r for language in self._analyzer.supported_languages
            for r in self._analyze(text, language, names=language == names_in)
        ]
        # The surest detector names the type, and names come last because they are the model's
        # guess. An overlap widens the mask, so nothing is left showing.
        found = []
        for r in sorted(results, key=lambda r: (r.entity_type == "PERSON", -r.score, r.start)):
            start, end, label = r.start, r.end, LABELS[r.entity_type]
            for other in [f for f in found if start < f[1] and end > f[0]]:
                found.remove(other)
                start, end, label = min(start, other[0]), max(end, other[1]), other[2]
            found.append((start, end, label))
        return sorted(found)

    def redact(self, text, keep=KEEP):
        """Return the text for each destination, and every detail found, masked or not."""
        spans = self.detect(text)
        found = [RecognizerResult(label, start, end, 1.0) for start, end, label in spans]
        texts = {
            destination: self._anonymizer.anonymize(
                text, list(found), operators(destination, keep)
            ).text
            for destination in keep
        }
        return texts, spans
