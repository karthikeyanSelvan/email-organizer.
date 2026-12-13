"""Email organizer workflow.

Folders (Gmail labels): Work/Parallel Loop, Work/Havells, Dev/GitHub,
Receipts & Billing, Accounts & Security, Newsletters.
Important mail is flagged with the "Important - Follow-up" label + star,
and a daily digest email reminds the user to follow up.
"""
import base64
import json
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import mistralai.workflows as workflows
from pydantic import BaseModel, Field

GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users/me"
LABEL_COLORS = {
    "Work/Parallel Loop": ("#16a766", "#ffffff"),
    "Work/Havells": ("#4a86e8", "#ffffff"),
    "Dev/GitHub": ("#666666", "#ffffff"),
    "Receipts & Billing": ("#ffbc6b", "#000000"),
    "Accounts & Security": ("#e66550", "#ffffff"),
    "Newsletters": ("#b99aff", "#000000"),
    "Important - Follow-up": ("#e07798", "#ffffff"),
}
FOLLOWUP_LABEL = "Important - Follow-up"


def _classify(sender: str, subject: str) -> tuple[str, bool]:
    s = sender.lower()
    subj = subject or ""
    low = subj.lower()
    if s.endswith("@parallelloop.ai"):
        label, important = "Work/Parallel Loop", True
    elif s.endswith("@havells.com"):
        label, important = "Work/Havells", True
    elif s.endswith("github.com"):
        label, important = "Dev/GitHub", bool(("failed" in low) or ("request" in low) or ("review" in low))
    elif any(k in low for k in ("invoice", "receipt", "billing", "statement")) or s.endswith("mail.anthropic.com"):
        label, important = "Receipts & Billing", True
    elif s.endswith("accounts.google.com") or s.endswith("langdock.com") or s.endswith("n8n.io") or any(
        k in low for k in ("security alert", "password", "sign in", "login")
    ):
        label, important = "Accounts & Security", bool("security" in low)
    elif any(
        d in s
        for d in (
            "pinterest.com", "zapier.com", "notion.so", "paper.design", "vercel.com",
            "mixpanel.com", "emergent.sh", "displaay.net", "designsystems.surf",
            "ramp.com", "wework.com", "google.com", "figma.com", "supermemory.ai", "apple.com",
        )
    ):
        label, important = "Newsletters", False
    else:
        label, important = "", False
    if not important and any(
        k in low for k in ("failed", "feedback", "invitation", "request", "review", "prototype", "action required", "urgent", "asap", "deadline")
    ):
        important = True
    return label, important


class GmailClient:
    """Gmail REST client authenticated with a token from the GMAIL_TOKEN workspace secret."""

    def __init__(self) -> None:
        raw = os.environ.get("GMAIL_TOKEN")
        if not raw:
            raise RuntimeError("GMAIL_TOKEN secret is not bound to this deployment")
        self.creds = json.loads(raw)
        self._token = None
        self._expiry = 0.0

    async def access_token(self) -> str:
        if self._token and time.time() < self._expiry - 60:
            return self._token
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": self.creds["client_id"],
                    "client_secret": self.creds["client_secret"],
                    "refresh_token": self.creds["refresh_token"],
                    "grant_type": "refresh_token",
                },
            )
            r.raise_for_status()
            data = r.json()
        self._token = data["access_token"]
        self._expiry = time.time() + float(data.get("expires_in", 3600))
        return self._token

    async def get(self, path: str, params: dict | None = None) -> Any:
        token = await self.access_token()
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.get(f"{GMAIL_API}{path}", headers={"Authorization": f"Bearer {token}"}, params=params)
            r.raise_for_status()
            return r.json()

    async def post(self, path: str, body: dict, params: dict | None = None) -> Any:
        token = await self.access_token()
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(f"{GMAIL_API}{path}", headers={"Authorization": f"Bearer {token}"}, json=body, params=params)
            r.raise_for_status()
            return r.json()


def _header(msg: dict, name: str) -> str:
    for h in msg.get("payload", {}).get("headers", []):
        if h.get("name", "").lower() == name.lower():
            return h.get("value", "")
    return ""


class OrganizeInput(BaseModel):
    days: int = Field(default=7, ge=1, le=90, description="How many days back to organize")
    dry_run: bool = Field(default=False, description="If true, report the plan without applying labels")


class FollowupInput(BaseModel):
    older_than_days: float = Field(default=1, ge=0.04, description="Follow-ups older than this many days are reminded")
    send_email: bool = Field(default=True, description="Send a digest email to yourself")


class OrganizerReport(BaseModel):
    scanned: int
    labeled: int
    flagged_important: int
    already_labeled: int
    label_counts: dict[str, int]


class FollowupReport(BaseModel):
    followups: list[dict[str, str]]
    email_sent: bool


@workflows.activity()
async def ensure_labels() -> dict[str, str]:
    """Create any missing Gmail labels; return name -> label id."""
    client = GmailClient()
    existing = {l["name"]: l["id"] for l in (await client.get("/labels")).get("labels", [])}
    for name, (bg, fg) in LABEL_COLORS.items():
        if name not in existing:
            created = await client.post(
                "/labels",
                {
                    "name": name,
                    "labelListVisibility": "labelShow",
                    "messageListVisibility": "show",
                    "color": {"backgroundColor": bg, "textColor": fg},
                },
            )
            existing[name] = created["id"]
    return existing


@workflows.activity()
async def scan_inbox(days: int) -> list[dict]:
    """List recent inbox messages with sender, subject, labels and internal date."""
    client = GmailClient()
    res = await client.get("/messages", {"q": f"in:inbox newer_than:{int(days)}d", "maxResults": 500})
    out = []
    for m in res.get("messages", []):
        full = await client.get(f"/messages/{m['id']}", {"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]})
        out.append(
            {
                "id": full["id"],
                "threadId": full.get("threadId"),
                "sender": _header(full, "From"),
                "subject": _header(full, "Subject"),
                "date": full.get("internalDate", "0"),
                "labelIds": full.get("labelIds", []),
            }
        )
    return out


@workflows.activity()
async def apply_labels(plan: list[dict], label_ids: dict[str, str]) -> dict:
    """Add folder labels and flag important messages (label + star)."""
    client = GmailClient()
    labeled = flagged = 0
    counts: dict[str, int] = {}
    for item in plan:
        add = [label_ids[label] for label in item["labels"] if label in label_ids]
        if item.get("important"):
            add.append(label_ids[FOLLOWUP_LABEL])
            add.append("STARRED")
        if not add:
            continue
        await client.post(f"/messages/{item['id']}/modify", {"addLabelIds": add, "removeLabelIds": []})
        labeled += 1
        if item.get("important"):
            flagged += 1
        for label in item["labels"]:
            counts[label] = counts.get(label, 0) + 1
    return {"labeled": labeled, "flagged": flagged, "counts": counts}


@workflows.activity()
async def collect_followups(older_than_days: float) -> list[dict]:
    """Find Important - Follow-up messages older than the threshold."""
    client = GmailClient()
    q = f"label:{FOLLOWUP_LABEL} older_than:{older_than_days}d"
    res = await client.get("/messages", {"q": q, "maxResults": 100})
    out = []
    for m in res.get("messages", []):
        full = await client.get(f"/messages/{m['id']}", {"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]})
        ts = int(full.get("internalDate", "0")) / 1000
        out.append(
            {
                "from": _header(full, "From"),
                "subject": _header(full, "Subject"),
                "date": datetime.fromtimestamp(ts, tz=timezone(timedelta(hours=5, minutes=30))).strftime("%d %b %Y %H:%M"),
                "link": f"https://mail.google.com/mail/u/0/#inbox/{full['id']}",
            }
        )
    return out


@workflows.activity()
async def send_digest(followups: list[dict]) -> bool:
    """Email yourself the follow-up digest."""
    if not followups:
        return False
    client = GmailClient()
    who = client.creds.get("user_email", "me")
    lines = [f"* {f['from']} - {f['subject']} ({f['date']})\n  {f['link']}" for f in followups]
    body = (
        f"From: {who}\r\nTo: {who}\r\n"
        'Content-Type: text/plain; charset="UTF-8"\r\n'
        f"Subject: Follow-up reminder: {len(followups)} email(s) need attention\r\n\r\n"
        + "\n".join(lines)
        + "\r\n"
    )
    await client.post("/messages/send", {"raw": base64.urlsafe_b64encode(body.encode()).decode()})
    return True


@workflows.workflow.define(name="email-organizer", workflow_display_name="Email Organizer", workflow_description="Organizes inbox into folders by sender/subject, flags important mail, and sends daily follow-up reminders.")
class EmailOrganizerWorkflow:
    @workflows.workflow.entrypoint
    async def run(self, input: OrganizeInput) -> OrganizerReport:
        label_ids = await ensure_labels()
        messages = await scan_inbox(input.days)
        folder_names = set(LABEL_COLORS) - {FOLLOWUP_LABEL}
        plan = []
        already = 0
        for m in messages:
            label, important = _classify(m["sender"], m["subject"])
            labels = [label] if label in folder_names else []
            if not labels:
                already += 1
            plan.append({"id": m["id"], "labels": labels, "important": important})
        if input.dry_run:
            counts = {}
            for p in plan:
                for l in p["labels"]:
                    counts[l] = counts.get(l, 0) + 1
            return OrganizerReport(
                scanned=len(messages), labeled=0, flagged_important=sum(1 for p in plan if p["important"]),
                already_labeled=already, label_counts=counts,
            )
        result = await apply_labels(plan, label_ids)
        return OrganizerReport(
            scanned=len(messages), labeled=result["labeled"], flagged_important=result["flagged"],
            already_labeled=already, label_counts=result["counts"],
        )


@workflows.workflow.define(name="email-followup-reminder", workflow_display_name="Email Follow-up Reminder", workflow_description="Reminds you daily to follow up on flagged important emails older than the threshold.")
class EmailFollowupWorkflow:
    @workflows.workflow.entrypoint
    async def run(self, input: FollowupInput) -> FollowupReport:
        followups = await collect_followups(input.older_than_days)
        sent = await send_digest(followups) if input.send_email and followups else False
        return FollowupReport(followups=followups, email_sent=sent)
