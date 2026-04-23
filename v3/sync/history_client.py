"""
Gmail incremental sync using the History API.

First V3 run:  fetches the current historyId and saves it. Falls back to
               a full scan via the existing GmailClient for the email data.
Subsequent runs: calls history.list(startHistoryId=…) to get only the message
               IDs added since the last sync — much faster than a full scan.

If the stored historyId has expired (Gmail keeps them for ~7 days), the client
signals a full re-sync automatically.
"""
import time
from datetime import datetime

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from auth.gmail_auth import get_credentials
from fetcher.gmail_client import GmailClient, METADATA_HEADERS


class HistoryClient:

    def __init__(self):
        creds = get_credentials(v2_mode=True)
        self.service = build("gmail", "v1", credentials=creds)

    # ── Public interface ───────────────────────────────────────────────────────

    def get_current_history_id(self) -> str:
        """Get the latest historyId from the Gmail profile endpoint."""
        profile = self.service.users().getProfile(userId="me").execute()
        return str(profile["historyId"])

    def get_new_message_ids(self, start_history_id: str) -> list[str] | None:
        """
        Return message IDs added since start_history_id.
        Returns None if the historyId has expired → caller should do a full sync.
        """
        ids: list[str] = []
        page_token = None

        try:
            while True:
                resp = (
                    self.service.users()
                    .history()
                    .list(
                        userId="me",
                        startHistoryId=start_history_id,
                        historyTypes=["messageAdded"],
                        pageToken=page_token,
                    )
                    .execute()
                )
                for record in resp.get("history", []):
                    for added in record.get("messagesAdded", []):
                        ids.append(added["message"]["id"])
                page_token = resp.get("nextPageToken")
                if not page_token:
                    break
        except HttpError as exc:
            if exc.resp.status in (404, 400):
                # historyId expired or invalid → need full re-sync
                return None
            raise

        return ids

    def fetch_message_metadata(self, message_id: str, retries: int = 3) -> dict:
        """Fetch a single message's metadata with retry on rate-limit errors."""
        for attempt in range(retries):
            try:
                return (
                    self.service.users()
                    .messages()
                    .get(
                        userId="me",
                        id=message_id,
                        format="metadata",
                        metadataHeaders=METADATA_HEADERS,
                    )
                    .execute()
                )
            except HttpError as exc:
                if exc.resp.status in (429, 500, 503) and attempt < retries - 1:
                    time.sleep(2**attempt)
                else:
                    raise


# ── Sync state helpers (operate directly on the DB session) ───────────────────

def load_sync_state(session):
    """Return the SyncState row (id=1) or None on first run."""
    from storage.models import SyncState
    return session.get(SyncState, 1)


def save_sync_state(session, history_id: str, emails_processed: int = 0) -> None:
    from storage.models import SyncState
    state = session.get(SyncState, 1)
    if state is None:
        state = SyncState(id=1, total_emails_processed=0)
        session.add(state)
    state.history_id = history_id
    state.last_sync_at = datetime.utcnow()
    state.total_emails_processed = (state.total_emails_processed or 0) + emails_processed
    state.last_error = None
    session.commit()


def record_sync_error(session, error: str) -> None:
    from storage.models import SyncState
    state = session.get(SyncState, 1)
    if state is None:
        state = SyncState(id=1)
        session.add(state)
    state.last_error = error[:500]
    state.last_error_at = datetime.utcnow()
    session.commit()
