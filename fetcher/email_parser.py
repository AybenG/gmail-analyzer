import re
from datetime import datetime
from email.utils import parseaddr, parsedate_to_datetime


def parse_message(raw: dict) -> dict:
    headers = {
        h["name"]: h["value"]
        for h in raw.get("payload", {}).get("headers", [])
    }

    raw_from = headers.get("From", "")
    sender_name, sender_email = parseaddr(raw_from)
    sender_email = sender_email.lower().strip()
    sender_domain = sender_email.split("@")[-1] if "@" in sender_email else ""

    list_unsub = headers.get("List-Unsubscribe", "")

    return {
        "id": raw["id"],
        "thread_id": raw.get("threadId"),
        "sender_name": sender_name,
        "sender_email": sender_email,
        "sender_domain": sender_domain,
        "subject": headers.get("Subject", ""),
        "date": _parse_date(headers.get("Date", "")),
        "snippet": raw.get("snippet", ""),
        "has_unsubscribe": bool(list_unsub),
        "list_unsubscribe": list_unsub,
        "list_unsubscribe_post": headers.get("List-Unsubscribe-Post", ""),
        "list_id": headers.get("List-ID", ""),
        "is_bulk": headers.get("Precedence", "").lower() in ("bulk", "list", "junk"),
    }


def _parse_date(date_str: str) -> datetime | None:
    try:
        return parsedate_to_datetime(date_str)
    except Exception:
        return None


def is_noreply(email: str) -> bool:
    local = email.split("@")[0] if "@" in email else email
    return bool(re.match(r"(no.?reply|noreply|do.?not.?reply|mailer.?daemon)", local, re.I))
