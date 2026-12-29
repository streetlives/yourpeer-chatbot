"""Score the made-up messages in cases.json against redactor/policy.py.

Usage: python tests/report.py [--url URL] [--release]

Fails if something new is missed or hidden. Known gaps are "missed" and "hidden" in cases.json. With --release, also fails if
any always-masked detail is missed, including the known gaps. Run that before switching on.
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from redactor.policy import ALWAYS_MASK, BEST_EFFORT, KEEP  # noqa: E402


def load():
    return json.loads(Path(__file__).with_name("cases.json").read_text("utf-8"))


def check(case, text, destination="saved", keep=KEEP):
    """Return (new leaks, wrongly hidden words) for one destination."""
    known = case.get("missed", [])
    leaked = [
        value for value, label in case["mask"].items()
        if value in text and value not in known and label not in keep[destination]
    ]
    hidden = [value for value, label in case["mask"].items()
              if label in keep[destination] and value not in text]
    accepted = case.get("hidden", [])
    return leaked, hidden + [w for w in case["keep"] if w not in text and w not in accepted]


def is_right(case, found):
    """A detection is right if it touches something the case says is private."""
    text = case["text"]
    spans = [(text.index(v), text.index(v) + len(v)) for v in case["mask"]]
    return any(found["start"] < end and found["end"] > start for start, end in spans)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", help="score a running container instead of this code")
    parser.add_argument("--release", action="store_true")
    args = parser.parse_args()
    if args.url:
        import httpx

        def redact(text):
            return httpx.post(f"{args.url}/redact", json={"text": text}).raise_for_status().json()
    else:
        from redactor.engine import Redactor

        engine = Redactor()

        def redact(text):
            texts, spans = engine.redact(text)
            return {"texts": texts, "detections": [{"start": s, "end": e} for s, e, _ in spans]}

    cases = load()
    total, masked = Counter(), Counter()
    detections = right = failures = words = hidden_words = 0
    for case in cases:
        reply = redact(case["text"])
        for destination in KEEP:
            leaked, hidden = check(case, reply["texts"][destination], destination)
            if leaked or hidden:
                failures += 1
                print(f"{destination}: {case['text']}\n  -> {reply['texts'][destination]}\n"
                      f"  leaked={leaked} wrongly hidden={hidden}")
        saved = reply["texts"]["saved"]
        for value, label in case["mask"].items():
            total[label] += 1
            masked[label] += value not in saved
        words += len(case["keep"])
        hidden_words += sum(word not in saved for word in case["keep"])
        detections += len(reply["detections"])
        right += sum(is_right(case, found) for found in reply["detections"])

    for title, labels in (("Always mask", ALWAYS_MASK), ("Best effort", BEST_EFFORT)):
        print(f"\n{title}: {sum(masked[x] for x in labels)}/{sum(total[x] for x in labels)}")
        for label in sorted(labels):
            print(f"  {label:<12} {masked[label]}/{total[label]}")
    recall = sum(masked.values()) / sum(total.values())
    precision = right / detections
    f2 = 5 * precision * recall / (4 * precision + recall)
    print(f"\n{len(cases)} messages. Recall {recall:.0%} (private details masked), "
          f"precision {precision:.0%} (masks that were right), F2 {f2:.2f}")
    print(f"Useful words kept: {words - hidden_words}/{words}")

    blockers = sum(total[x] - masked[x] for x in ALWAYS_MASK)
    print(f"Release check: {str(blockers) + ' always-masked details missed' if blockers else 'passed'}")
    return 1 if failures or (args.release and blockers) else 0


if __name__ == "__main__":
    sys.exit(main())
