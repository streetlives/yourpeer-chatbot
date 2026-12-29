"""Score the synthetic cases. Usage: python tests/report.py [tuning|holdout] [--url URL]"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))


def check(case, redacted):
    """Return new leaks and wrongly masked words. A case's "missed" list holds known gaps."""
    leaked = [v for v in case["mask"] if v in redacted and v not in case.get("missed", [])]
    lost = [v for v in case["keep"] if v not in redacted]
    return leaked, lost


def load(name=None):
    cases = json.loads(Path(__file__).with_name("cases.json").read_text("utf-8"))
    return [c for c in cases if name in (None, c["set"])]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("set", nargs="?", choices=["tuning", "holdout"])
    parser.add_argument("--url", help="score a running container instead of this code")
    args = parser.parse_args()
    if args.url:
        import httpx

        def redact(text):
            return httpx.post(f"{args.url}/redact", json={"text": text}).raise_for_status().json()["text"]
    else:
        from redactor.engine import Redactor

        engine = Redactor()

        def redact(text):
            return engine.redact(text)[0]

    cases = load(args.set)
    to_mask = to_keep = leaks = losses = known = 0
    for case in cases:
        redacted = redact(case["text"])
        leaked, lost = check(case, redacted)
        to_mask += len(case["mask"])
        to_keep += len(case["keep"])
        leaks += len(leaked)
        known += len(case.get("missed", []))
        losses += len(lost)
        if leaked or lost:
            print(f"{case['text']}\n  -> {redacted}\n  leaked={leaked} wrongly masked={lost}")
    print(f"{len(cases)} messages: masked {to_mask - leaks - known}/{to_mask} private details "
          f"({known} known gaps), "
          f"kept {to_keep - losses}/{to_keep} useful words")
    return 1 if leaks or losses else 0


if __name__ == "__main__":
    sys.exit(main())
