# YourPeer redactor

A small local service that masks private details in chat messages. Microsoft Presidio's own detectors do most of the work. We add three small ones, for EBT cards, driver licenses written with spaces, and the last four digits of a Social Security number. The chatbot uses it when `REDACTOR_MODE` is `shadow` or `on` (see `docs/design/PII_REDACTION.md`).

## Run it

```bash
cd presidio-service
docker compose up --build -d --wait
curl -s localhost:8080/redact -H 'content-type: application/json' \
  -d '{"text":"I am Maria Lopez, call 212-555-0147"}'
docker compose down
```

It listens on this computer only. The port has no login, so don't expose it.

## What it does

- **Masks:** phone, email, links, IP addresses, names, Social Security, passport, license and Medicare numbers, EBT, card, bank and routing numbers, and dates such as 04/12/2001.
- **Keeps:** age, gender, race, ethnicity, sexual orientation, borough, neighborhood, service names.
- **Never logs or stores message text.** Logs hold only counts, such as `{'PHONE': 1}`.

Masking is best effort. Don't promise users that everything is caught.

## Where to change things

| To change | Edit |
|---|---|
| Detectors, hint words, language models, score cutoff | `redactor/presidio.yaml` |
| What must be masked, and what each destination may see | `redactor/policy.py` |
| Words that are never masked | `redactor/allow_list.txt` |

`/redact` returns one text per destination: `ai` for the AI provider and `saved` for stored records. Both mask the same details today. To let one keep a detail, add its label to `KEEP` in `policy.py`.

If `presidio.yaml` is missing or broken, the service won't start. Presidio alone would quietly use its defaults.

## Known gaps

`tests/cases.json` holds 236 made-up messages with 125 private details. The service masks 107 and hides none of the 257 useful words. All 85 always-mask details are caught, but some of the rules were tuned on these messages, so expect misses on real ones.

**These would reach the AI provider and saved chats if `REDACTOR_MODE=on`:**

- Street addresses and PO boxes: none caught
- Birth dates written with words ("July 4, 1990") or dashes ("9-3-85")
- Some names, such as a name that is also a neighborhood
- Four digits called "my last four" without saying of what

The chatbot's built-in rules catch most street addresses today, so compare the two in `shadow` before using `on`. Also:

- Three groups of three digits near a word like "license" are masked, even "license plates 200 300 400"

- Numbers written as words, such as "five five five"
- Languages other than English and Spanish
- Names in messages that mix the two, such as "I am Maria Lopez, mi medicaid es ...". Names are checked in one language per message
- Any full date such as 4/15/2026 is masked, even an appointment
- A missing space can look like a link, so "shelter.im scared" loses a word
- A new service named after a person may be masked until it is added to `redactor/allow_list.txt`

## Test it

```bash
pip install -r requirements.txt -c constraints.txt pytest httpx
python -m pytest tests                                  # the code
python tests/report.py                                  # scores by type, recall, precision and F2
python tests/report.py --release                        # fails if any always-mask detail is missed
python tests/report.py --url http://localhost:8080      # score the running container
```

GitHub builds the image and runs both on every pull request that changes this folder (`.github/workflows/presidio-service.yml`). It does not publish the image.

All messages in `tests/cases.json` are made up. Never add real chats.
