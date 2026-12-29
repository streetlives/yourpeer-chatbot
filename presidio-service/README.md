# YourPeer redactor

A small local service that masks private details in chat messages. Only Microsoft Presidio's own detectors decide what is private. There are no custom detection rules. The chatbot uses it when `REDACTOR_MODE` is `shadow` or `on` (see `docs/design/PII_REDACTION.md`).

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

- **Masks:** phone, email, links, IP addresses, names, Social Security, passport, license and Medicare numbers, card, bank and routing numbers, and dates such as 04/12/2001.
- **Keeps:** age, gender, race, ethnicity, sexual orientation, borough, neighborhood, service names.
- **Never logs or stores message text.** Logs hold only counts, such as `{'PHONE': 1}`.

Masking is best effort. Don't promise users that everything is caught.

## Known gaps

Presidio's detectors miss 18 of the 58 private details in `tests/cases.json`. Each one is listed there under `missed`. **These reach the AI provider and saved chats when `REDACTOR_MODE=on`:**

- Street addresses and PO boxes
- Dates written with words ("July 4, 1990") or dashes ("9-3-85")
- Medicaid IDs and EBT card numbers
- Social Security and license numbers with unusual spacing
- Some names, such as a name that is also a neighborhood

The chatbot's built-in rules catch most of these today, so switching to `on` masks fewer of them. Also:

- Numbers written as words, such as "five five five"
- Languages other than English and Spanish
- Any full date such as 4/15/2026 is masked, even an appointment
- A missing space can look like a link, so "shelter.im scared" loses a word
- A new service named after a person may be masked until it is added to `redactor/known_terms.txt`

## Test it

```bash
pip install -r requirements.txt -c constraints.txt pytest httpx
python -m pytest tests                                  # the code
python tests/report.py --url http://localhost:8080      # the running container
```

GitHub builds the image and runs both on every pull request that changes this folder (`.github/workflows/presidio-service.yml`). It does not publish the image.

All messages in `tests/cases.json` are made up. Never add real chats.
