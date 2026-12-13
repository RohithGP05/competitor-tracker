# Competitor Tracker

Automated competitor intelligence pipeline that monitors pricing pages, newsroom/blog RSS feeds, and Google Play / Apple App Store release notes, detects changes against SQLite snapshots, summarizes updates with Claude, and pushes alerts to Google Sheets and Telegram/Slack.

## Project Structure

```text
competitor-tracker/
├── config/companies.yaml       # URLs, sources, selectors per company
├── collectors/
│   ├── pricing.py              # scrape pricing pages
│   ├── rss.py                  # newsroom/blog feeds
│   └── appstore.py             # Play Store + App Store release notes
├── core/
│   ├── schema.py               # common data model
│   ├── storage.py              # SQLite read/write
│   ├── diff.py                 # change detection
│   └── summarizer.py           # Claude API insights
├── outputs/
│   ├── sheets.py               # push to Google Sheets
│   └── alerts.py               # Telegram/Slack/email
├── tests/
├── .github/workflows/daily.yml
├── main.py
├── requirements.txt
└── README.md
```

## Setup

1. Create and activate a virtual environment, then install dependencies:

   ```powershell
   python -m venv .venv
   .venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   playwright install chromium
   ```

2. Configure local environment variables by copying `.env.example` to `.env` (already created locally and gitignored) and filling in:
   - `ANTHROPIC_API_KEY`
   - `GOOGLE_SERVICE_ACCOUNT_FILE` (or `GOOGLE_SERVICE_ACCOUNT_JSON`) and `GOOGLE_SHEETS_SPREADSHEET_ID`
   - `TELEGRAM_BOT_TOKEN` & `TELEGRAM_CHAT_ID` (and/or `SLACK_WEBHOOK_URL`)

3. Add the same values to **GitHub Repository Settings → Secrets and variables → Actions** for the `.github/workflows/daily.yml` workflow.

4. Run tests and the tracker:

   ```powershell
   pytest
   python main.py
   ```

