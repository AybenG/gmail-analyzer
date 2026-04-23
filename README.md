# Gmail Inbox Analyzer — V1

Read-only inbox analysis tool. Scans your Gmail, classifies senders, and produces a ranked report.
**No emails are modified, deleted, archived, or unsubscribed.**

## Setup

### 1. Google Cloud — Gmail API credentials
1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Create a new project (or use existing)
3. Enable the **Gmail API**
4. Go to **APIs & Services → Credentials**
5. Create **OAuth 2.0 Client ID** → Desktop App
6. Download the JSON → save as `credentials.json` in this folder

### 2. Python environment

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 3. Configure environment

```bash
cp .env.example .env
# Edit .env — add your ANTHROPIC_API_KEY or OPENAI_API_KEY
```

### 4. Run

```bash
# Full run (fetch + classify + report)
python main.py

# Custom options
python main.py --days 60 --top 100

# Skip fetch (re-classify existing data)
python main.py --skip-fetch

# Rules only, no LLM calls
python main.py --no-llm
```

First run will open a browser for Google OAuth consent. After approval, `token.json` is saved locally.

## Output

- `output/report.json` — machine-readable structured data
- `output/report.md` — human-readable markdown table

## Categories

| Category | Description |
|---|---|
| `transactional_important` | Receipts, orders, security alerts, 2FA |
| `work_school_important` | Job platforms, .edu, work communication |
| `personal_human` | Real person-to-person email |
| `system_automated` | GitHub, CI, calendar, system notifications |
| `newsletter` | Subscription newsletters, digests |
| `promotion_marketing` | Sales, discounts, marketing campaigns |
| `spam_suspicious` | Suspicious or spam-like senders |
| `unknown` | Could not classify with confidence |

## Safety

- Uses `gmail.readonly` scope only — cannot modify mailbox
- No emails are sent, deleted, archived, or unsubscribed
- All data stays local (SQLite in `data/`)
