# Data Retention

All periods are set in `backend/app/privacy/retention.py`. They are proposed values that
Streetlives has not confirmed yet. Changing a number there changes the app. A test keeps this
table and the browser's copy (`frontend-next/src/lib/retention.ts`) in step.

| Data | Constant | Value | Why |
|---|---|---|---|
| Active chat, in the backend and the browser | `ACTIVE_CHAT_MINUTES` | 30 minutes idle | Phones are often shared |
| Saved chats | `SAVED_CHAT_DAYS` | 14 days | Long enough to investigate a problem |
| Chats where a crisis was detected | `CRISIS_CHAT_DAYS` | 14 days | Applies to the whole chat |
| Feedback | `FEEDBACK_DAYS` | 14 days | Anonymous yes/no location ratings stay for the Locations page |
| Individual searches | `SEARCH_DAYS` | 14 days | Daily totals stay |
| AI usage records | `AI_CALL_DAYS` | 14 days | Daily totals stay |
| Requests for a navigator | `HANDOFF_DAYS` | 14 days from the request | Contact details go sooner, when the case closes |
| Who opened which record | `STAFF_ACCESS_DAYS` | 365 days | Holds no chat text |
| Server logs | `SERVER_LOG_DAYS` | 14 days | **Set in hosting, not enforced here** |
| Backups | `BACKUP_DAYS` | 7 days | **Set in hosting, not enforced here** |
| AI provider | `AI_PROVIDER_DAYS` | 30 days | **Set by the provider's terms, not confirmed** |

## How expiry works

- Expired records are hidden from every admin page at once, including after a restart.
- An hourly job, which also runs at startup, removes expired sessions, handoffs and staff access
  records from SQLite.
- Expired chats, searches and AI records are erased only when `RETENTION_DELETE_ENABLED=true`.
  This also erases records saved before these limits existed and cannot be undone, so take the
  decision before switching it on. Until then they stay in the database, hidden.
- Erased rows are overwritten in the SQLite file. Copies in backups last until the backup expires.
- The browser clears an idle chat the next time the page is opened. It keeps the last service
  results, which contain no messages from the person.

## Handoffs

Off by default. Needs `HANDOFF_ENABLED=true`, `STAFF_ACCOUNTS` and `PILOT_DB_PATH`. Before
switching it on, agree who answers requests and how quickly: the form tells people that a navigator
will contact them.

- The form is separate from the chat. Names and contact details never reach the AI or transcripts.
- Staff see the need, area, age and gender of waiting requests. Contact details and background
  (such as LGBTQ+ or veteran) appear only to the navigator who takes the request. Background is
  included only if the person ticks the box.
- Contact details are stored unmasked in SQLite until the case closes or expires, so the disk must
  be encrypted by the host.
