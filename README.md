# Email Organizer (Mistral Workflow)

A Mistral Workflow that organizes Gmail into folders, flags important emails, and sends daily follow-up reminders.

## Workflows

- **email-organizer** - input: {"days": 7, "dry_run": false}. Labels recent inbox mail into Work/Parallel Loop, Work/Havells, Dev/GitHub, Receipts & Billing, Accounts & Security, Newsletters, and flags important mail with the "Important - Follow-up" label + star.
- **email-followup-reminder** - input: {"older_than_days": 1, "send_email": true}. Sends you a digest of flagged emails older than the threshold.

## Configuration

The worker reads Gmail credentials from the `GMAIL_TOKEN` workspace secret (bound as an env var), a JSON object:

```json
{"client_id": "...", "client_secret": "...", "refresh_token": "...", "user_email": "you@example.com"}
```

Scope required: https://www.googleapis.com/auth/gmail.modify
