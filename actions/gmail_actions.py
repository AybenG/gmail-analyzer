"""
Gmail API write operations for V2.
Requires gmail.modify scope (token_v2.json).
All methods return a result dict — callers decide what to do with failures.
"""
import time
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from auth.gmail_auth import get_credentials
from config.settings import settings


class GmailActionsClient:

    def __init__(self):
        creds = get_credentials(v2_mode=True)
        self.service = build("gmail", "v1", credentials=creds)
        self._label_cache: dict[str, str] = {}  # name → id

    # ── Labels ─────────────────────────────────────────────────────────────────

    def get_or_create_label(self, name: str) -> str:
        """Return label ID, creating the label if it doesn't exist."""
        if name in self._label_cache:
            return self._label_cache[name]

        existing = self.service.users().labels().list(userId="me").execute()
        for label in existing.get("labels", []):
            if label["name"].lower() == name.lower():
                self._label_cache[name] = label["id"]
                return label["id"]

        created = self.service.users().labels().create(
            userId="me",
            body={"name": name, "labelListVisibility": "labelShow", "messageListVisibility": "show"},
        ).execute()
        self._label_cache[name] = created["id"]
        return created["id"]

    def apply_label_to_sender(self, sender_email: str, label_name: str) -> dict:
        """Apply label to all inbox messages from sender_email."""
        try:
            label_id = self.get_or_create_label(label_name)
            ids = self._get_message_ids(sender_email)
            if not ids:
                return {"success": True, "messages_affected": 0, "detail": "No messages found"}
            count = self._batch_modify(ids, add_labels=[label_id])
            return {"success": True, "messages_affected": count, "label_name": label_name}
        except HttpError as exc:
            return {"success": False, "messages_affected": 0, "error": str(exc)}

    # ── Archive ────────────────────────────────────────────────────────────────

    def archive_sender_emails(self, sender_email: str) -> dict:
        """Remove INBOX label from all messages by sender (archive without delete)."""
        try:
            ids = self._get_message_ids(sender_email)
            if not ids:
                return {"success": True, "messages_affected": 0, "detail": "No messages found"}
            count = self._batch_modify(ids, remove_labels=["INBOX"])
            return {"success": True, "messages_affected": count}
        except HttpError as exc:
            return {"success": False, "messages_affected": 0, "error": str(exc)}

    # ── Internals ──────────────────────────────────────────────────────────────

    def _get_message_ids(self, sender_email: str) -> list[str]:
        cap = settings.v2_max_archive_per_sender
        ids: list[str] = []
        page_token = None
        while True:
            resp = (
                self.service.users()
                .messages()
                .list(userId="me", q=f"from:{sender_email}", maxResults=100, pageToken=page_token)
                .execute()
            )
            ids.extend(m["id"] for m in resp.get("messages", []))
            page_token = resp.get("nextPageToken")
            if not page_token or len(ids) >= cap:
                break
        return ids[:cap]

    def _batch_modify(
        self,
        message_ids: list[str],
        add_labels: list[str] | None = None,
        remove_labels: list[str] | None = None,
    ) -> int:
        """Modify labels in chunks of 1000 (Gmail API limit)."""
        add_labels = add_labels or []
        remove_labels = remove_labels or []
        total = 0
        for i in range(0, len(message_ids), 1000):
            chunk = message_ids[i : i + 1000]
            self.service.users().messages().batchModify(
                userId="me",
                body={"ids": chunk, "addLabelIds": add_labels, "removeLabelIds": remove_labels},
            ).execute()
            total += len(chunk)
            if i + 1000 < len(message_ids):
                time.sleep(0.3)  # stay within rate limits
        return total
