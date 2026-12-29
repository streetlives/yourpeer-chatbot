# YourPeer redactor

A small local service that masks private details in chat messages. Microsoft Presidio's own detectors do most of the work. We add five: street addresses, birth dates, EBT cards, driver licenses written with spaces, and the last four digits of a Social Security number. The chatbot uses it when `REDACTOR_MODE` is `shadow` or `on` (see `docs/design/PII_REDACTION.md`).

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

- **Masks:** phone, email, links, IP addresses, names, Social Security, passport, license and Medicare numbers, EBT, card, bank and routing numbers, home and mailing addresses, and birth dates.
- **Keeps:** age, gender, race, ethnicity, sexual orientation, borough, neighborhood, ZIP code, service names, addresses that read like a public place, and appointment dates.
- **Never logs or stores message text.** Logs hold only counts, such as `{'PHONE': 1}`.

Masking is best effort. Don't promise users that everything is caught.

## Health checks

| Check | What it asks | If it keeps failing |
|---|---|---|
| `GET /health` | Is the program responding? | Restart it |
| `GET /ready` | Can it still mask? It masks two built-in, made-up messages, one in English and one in Spanish | Stop sending it messages, and alert someone |

`/ready` answers `200` with `ready`, or `503` with `not ready`. It gives no reason, and logs only the error type. Neither check answers until both language models are loaded.

Check every 10 seconds, wait up to 3 seconds, and act after 3 failures in a row. Allow 60 seconds to start. The image's own Docker check uses `/health`. Set up `/ready` wherever the service is hosted.

## Where to change things

| To change | Edit |
|---|---|
| Detectors, hint words, language models, score cutoff | `redactor/presidio.yaml` |
| What must be masked, and what each destination may see | `redactor/policy.py` |
| Words that are never masked | `redactor/allow_list.txt` |

`/redact` returns one text per destination: `ai` for the AI provider and `saved` for stored records. Both mask the same details today. To let one keep a detail, add its label to `KEEP` in `policy.py`.

If `presidio.yaml` is missing or broken, the service won't start. Presidio alone would quietly use its defaults.

## Known gaps

`tests/cases.json` holds 655 made-up messages with 327 private details. The service masks 318, including all 85 always-mask details, and keeps 466 of 474 useful words. The rules were tuned on these messages, so expect more misses on real ones. Before the last fixes, 100 private addresses and birth dates the rules had never seen scored 86, and 96 of 100 useful details stayed readable.

Each known gap is listed in `cases.json` as `missed` or `hidden`.

**These would reach the AI provider and saved chats if `REDACTOR_MODE=on`:**

- Addresses in an unusual order ("on Broadway, number 5214"), or next to words that suggest a public place ("the closest soup kitchen to my house 168 Bay 23rd St")
- Birth dates after 2012, or with no year, unless a birth word is beside them
- Some names, such as a name that is also a neighborhood
- Four digits called "my last four" without saying of what

**These are hidden by mistake:**

- Some public addresses with no clear sign that they are public
- Some street and place names that look like people, such as "Lex" or "JFK"
- Any full date from 1920 to 2012, even one that isn't a birth date
- Three groups of three digits near a word like "license", even "license plates 200 300 400"

Compare it with the chatbot's built-in rules in `shadow` before using `on`. Also not handled:

- Numbers written as words, such as "five five five"
- Languages other than English and Spanish
- Names in messages that mix the two, such as "I am Maria Lopez, mi medicaid es ...". Names are checked in one language per message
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
