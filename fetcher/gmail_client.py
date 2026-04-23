import time
from datetime import datetime, timedelta
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from auth.gmail_auth import get_credentials

METADATA_HEADERS = [
    "From",
    "Subject",
    "Date",
    "List-Unsubscribe",
    "List-Unsubscribe-Post",
    "List-ID",
    "Precedence",
    "X-Mailer",
]


class GmailClient:
    def __init__(self):
        creds = get_credentials()
        self.service = build("gmail", "v1", credentials=creds)

    def fetch_message_ids(self, days: int = 90) -> list[str]:
        cutoff = datetime.now() - timedelta(days=days)
        query = f"after:{cutoff.strftime('%Y/%m/%d')}"
        ids = []
        page_token = None

        while True:
            resp = (
                self.service.users()
                .messages()
                .list(userId="me", q=query, maxResults=500, pageToken=page_token)
                .execute()
            )
            ids.extend(m["id"] for m in resp.get("messages", []))
            page_token = resp.get("nextPageToken")
            if not page_token:
                break

        return ids

    def fetch_message_metadata(self, message_id: str, retries: int = 3) -> dict:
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
            except HttpError as e:
                if e.resp.status in (429, 500, 503) and attempt < retries - 1:
                    time.sleep(2 ** attempt)
                else:
                    raise
