import os
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from config.settings import settings

SCOPES_V1 = ["https://www.googleapis.com/auth/gmail.readonly"]
SCOPES_V2 = ["https://www.googleapis.com/auth/gmail.modify"]


def get_credentials(v2_mode: bool = False) -> Credentials:
    scopes = SCOPES_V2 if v2_mode else SCOPES_V1
    # Separate token files so switching modes forces a fresh OAuth flow
    token_path = settings.token_path.replace(".json", "_v2.json") if v2_mode else settings.token_path

    creds = None
    if os.path.exists(token_path):
        creds = Credentials.from_authorized_user_file(token_path, scopes)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(
                settings.google_credentials_path, scopes
            )
            creds = flow.run_local_server(port=0)
        with open(token_path, "w") as token_file:
            token_file.write(creds.to_json())

    return creds
