# YourPeer redactor

A small local service that masks private details in chat messages. Microsoft Presidio's own detectors do most of the work. `redactor/rules.py` adds English and Spanish rules for what they miss, such as street addresses, birth dates and Medicaid IDs. The chatbot uses it when `REDACTOR_MODE` is `shadow` or `on` (see `docs/design/PII_REDACTION.md`).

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

- **Masks:** phone, email, links, IP addresses, government and account numbers, birth dates, street addresses, names.
- **Keeps:** age, gender, race, ethnicity, sexual orientation, borough, neighborhood, service names.
- **Never logs or stores message text.** Logs hold only counts, such as `{'PHONE': 1}`.

Masking is best effort. Don't promise users that everything is caught.

## Known gaps

- Numbers written as words, such as "five five five"
- Languages other than English and Spanish
- Any full date such as 4/15/2026 is masked, even an appointment
- A new service named after a person may be masked until it is added to `redactor/known_terms.txt`

## Test it

```bash
pip install -r requirements.txt -c constraints.txt pytest httpx
python -m pytest tests                                  # the code
python tests/report.py --url http://localhost:8080      # the running container
```

GitHub builds the image and runs both on every pull request that changes this folder (`.github/workflows/presidio-service.yml`). It does not publish the image.

All messages in `tests/cases.json` are made up. Never add real chats.
