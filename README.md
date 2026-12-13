# Competitor Tracker

Automated competitor intelligence pipeline monitoring **Netflix (India)**, **Spotify (India)**, and **YouTube Premium (India)** across pricing tiers, newsrooms, and mobile app releases & ratings.

## Problem & Why It Matters

Pricing, product, and growth teams rely on timely visibility into competitor moves:
- **Pricing shifts & tier packaging**: Detecting when a competitor raises prices, launches a lower-priced mobile/student tier, or retires a plan helps teams recalibrate acquisition offers and retention promos quickly.
- **Product & release velocity**: Monitoring iOS/Android app updates and newsroom announcements connects packaging changes to feature launches.
- **Automated triage**: Instead of manually checking competitor pages every week, teams get structured change logs, 2-sentence AI insights, and instant Slack/Telegram alerts only when something actually changes.

---

## Architecture

```mermaid
flowchart LR
    YAML["config/companies.yaml"] --> Collectors
    subgraph Collectors
        R["rss.py (Newsrooms)"]
        A["appstore.py (Play Store + iOS)"]
        P["pricing.py (BS4 + Playwright fallback)"]
    end
    Collectors -->|"CompetitorRecord + ScrapeLog"| Diff["core/diff.py + SQLite (snapshots, observations, changes, scrape_log)"]
    Diff -->|"DetectedChange"| LLM["core/summarizer.py (Gemini / Groq / Claude insights)"]
    LLM --> Outputs
    subgraph Outputs
        GS["outputs/sheets.py (4-tab Google Sheet)"]
        AL["outputs/alerts.py (Telegram / Slack High & Alert)"]
        UI["dashboard.py / Looker Studio"]
    end
```

---

## Live Screenshots

### 1. Executive Dashboard (`dashboard.py`)
![Executive Dashboard](doc/dashboard.png)

### 2. 4-Tab Styled Google Sheet (`Current Pricing`, `Change Log`, `News`, `App Releases`)
![Google Sheet Current Pricing](doc/sheets.png)

### 3. Rich Telegram Alert (`--demo` simulated price hike)
![Telegram Alert Channel](doc/telegram_alert.png)

### 4. Automated GitHub Actions Run
![GitHub Actions Workflow](doc/actions.png)

---

## Phase 1 Recon Findings

Before writing collectors, each target was inspected for static HTML rendering, hidden JSON payloads, RSS feeds, and `robots.txt` policies:

| Company | Surface | URL | Static HTML? | Hidden JSON / Feed | `robots.txt` Notes |
| --- | --- | --- | --- | --- | --- |
| **Netflix** | India Pricing | `https://help.netflix.com/en/node/24926` | Yes (`Mobile ₹149`, `Basic ₹199`, `Standard ₹499`, `Premium ₹649`) | Not needed (Playwright fallback available) | Allows `/en/node/24926`; disallows `/article`, `/search`, `/browse` |
| **Netflix** | Newsroom | `https://about.netflix.com/en/feed.xml` | XML RSS | Discovered via `<link rel="alternate" type="application/rss+xml" href="/en/feed.xml">` | Disallows `/api/` only |
| **Netflix** | App Stores | Play `com.netflix.mediaclient`, iOS `363590051` | API/Scraper | iTunes Lookup (`country=in`) + `google-play-scraper` | Play Store reports `Varies with device` + `lastUpdatedOn` |
| **Spotify** | India Pricing | `https://www.spotify.com/in-en/premium/` | Yes (SSR) | `<script id="__NEXT_DATA__">` contains structured `plans` array (`Standard ₹139`, `Platinum ₹299`, `Student ₹69`) | Allows `/in-en/premium/` |
| **Spotify** | Newsroom | `https://newsroom.spotify.com/feed/` | XML RSS | WordPress RSS feed | `Disallow:` (open) |
| **Spotify** | App Stores | Play `com.spotify.music`, iOS `324684580` | API/Scraper | iTunes Lookup (`country=in`) + `google-play-scraper` | Play Store reports `Varies with device` + `lastUpdatedOn` |
| **YouTube** | India Pricing | `https://www.youtube.com/premium` | Yes (SSR) | `ytInitialData` `offerCards` (`Individual ₹149`, `Two-person ₹219`, `Family ₹299`, `Student ₹89`) | Allows `/premium` |
| **YouTube** | Blog / News | `https://blog.youtube/rss/` | XML RSS | Official YouTube Blog RSS feed (20 entries) | Open RSS feed |
| **YouTube** | App Stores | Play `com.google.android.youtube`, iOS `544007664` | API/Scraper | iTunes Lookup (`country=in`) + `google-play-scraper` + rating tracking | Tracks version + store rating |

---

## How It Works (`collectors -> diff -> insight -> alert`)

1. **Common Schema (`core/schema.py`)**: Every collector outputs the same `CompetitorRecord`:
   `company | signal_type | item_name | value | currency | url | captured_at | raw_hash` (`signal_type` in `pricing`, `news`, `app_release`).
2. **Collectors (`collectors/`)**:
   - `rss.py`: Fetches newsroom feeds via `feedparser` (title, link, published date).
   - `appstore.py`: Fetches Play Store (`google-play-scraper`) and Apple App Store (`itunes.apple.com/lookup?id=...&country=in`) version, release date, and release notes.
   - `pricing.py`: Uses `requests` + `BeautifulSoup` first, with a `Playwright` fallback if needed.
   - All collectors use a polite `User-Agent`, `1.5s` delay between requests, `try/except` logging into `scrape_log`, and raw HTML/JSON archival under `data/raw/`.
3. **Storage & Diff Engine (`core/storage.py`, `core/diff.py`)**:
   - Persists `snapshots`, `changes`, and `scrape_log` in SQLite (`data/competitor_tracker.db`).
   - Severity rules:
     - `price_change` (with automatic `₹` and `%` delta) / `new_plan` / `removed_plan` -> **High**
     - `new_news_item` / `rating_shift` (`>= 0.2` stars) -> **Medium**
     - `new_app_version` -> **Low** (**Medium** if release notes mention a feature keyword)
     - `scrape_failure` -> **Alert** (with a **zero-plan sanity guard**: if a pricing scrape returns 0 plans, it triggers a system `Alert` instead of marking all plans removed).
4. **LLM Insight Layer (`core/summarizer.py`)**:
   - Sends only structured change JSON to your configured LLM (**Gemini free tier** via `GEMINI_API_KEY`, **Groq free tier** via `GROQ_API_KEY`, or **Claude** via `ANTHROPIC_API_KEY`) and expects JSON `{summary, why_it_matters, severity}` (max 2 sentences, no invented numbers). Includes deterministic fallback if no LLM key is set.
   - `python main.py --weekly-digest` summarizes the last 7 days of changes.
5. **Outputs (`outputs/`, `dashboard.py`)**:
   - **Google Sheets (`outputs/sheets.py`)**: Syncs `Current Pricing`, `Change Log`, `News`, and `App Releases` tabs (ready for Looker Studio).
   - **Alerts (`outputs/alerts.py`)**: Dispatches Telegram/Slack notifications for `High` and `Alert` severities.
   - **Dashboard (`dashboard.py`)**: Local Streamlit dashboard displaying the Netflix vs. Spotify pricing comparison table, change timeline, severity filter, app releases, and scrape health.

---

## Setup & Usage

1. **Install dependencies**:
   ```powershell
   python -m venv .venv
   .venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   playwright install chromium
   ```
2. **Configure environment variables**: Fill in `.env` (see `.env.example`) locally and add the same values to GitHub Repository Secrets for [`.github/workflows/daily.yml`](.github/workflows/daily.yml):
   - `GEMINI_API_KEY` (free tier) or `GROQ_API_KEY` (free tier) or `ANTHROPIC_API_KEY`
   - `GOOGLE_SERVICE_ACCOUNT_FILE` / `GOOGLE_SERVICE_ACCOUNT_JSON`
   - `GOOGLE_SHEETS_SPREADSHEET_ID`
   - `TELEGRAM_BOT_TOKEN` & `TELEGRAM_CHAT_ID` (and/or `SLACK_WEBHOOK_URL`)
3. **Run tests & pipeline**:
   ```powershell
   pytest
   python main.py
   ```
4. **Launch local Streamlit dashboard** (optional, requires `pip install streamlit pandas`; or deploy `dashboard.py` to Streamlit Community Cloud / share your Google Sheet as **Anyone with the link can view** for reviewers):
   ```powershell
   streamlit run dashboard.py
   ```

---

## Demo Mode (Simulated Change)

Real competitor prices rarely change on demand. Use `--demo` to seed a **simulated** previous Spotify `Premium Standard` price (`119 INR`) before running the live collectors (`139 INR`):

```powershell
python main.py --demo
```

> **Note**: Any change triggered by `--demo` is **simulated** for demonstration purposes and is explicitly prefixed with `[SIMULATED DEMO]` in console output, `changes`, and alert payloads. Running `python main.py` twice normally demonstrates live baseline capture followed by `0 change(s)` ("no change" behavior).

---

## How to Add a New Company

For **static, card-based pricing pages**, RSS feeds, and standard Play Store / App Store apps, append a new entry under `companies:` in `config/companies.yaml` using `parser: "css"` (sites using custom embedded SPA JSON such as `__NEXT_DATA__` or `ytInitialData` require adding a small parser function in `collectors/pricing.py`):

```yaml
  - name: "ExampleCo"
    slug: "exampleco"
    pricing:
      url: "https://example.com/pricing"
      parser: "css"
      currency: "INR"
      billing_period: "month"
      use_playwright: false
      playwright_fallback: true
      selectors:
        tier_cards: ".pricing-card"
        tier_name: "h3"
        price: ".price-amount"
    rss:
      feeds:
        - "https://example.com/blog/feed/"
    appstore:
      play_store_id: "com.example.app"
      app_store_id: "123456789"
      country: "in"
```

---

## Limitations

- **JS-heavy pages & layout drift**: Sites that change CSS classes or `__NEXT_DATA__` schemas can break parsers; mitigated via Playwright fallback and the zero-plan sanity guard.
- **Geo-variance & regional pricing**: Running on GitHub Actions (`ubuntu-latest` US runners) may trigger IP-based geo-redirects for localized pricing pages unless region-pinned URLs (`/in-en/premium/`, `country=in`) are used.
- **ToS & `robots.txt`**: Collectors run at low daily frequency with a transparent `User-Agent` and request delays, and avoid disallowed paths.
- **Play Store version strings**: Large Android apps often report `"Varies with device"`, so Play Store tracking combines `version` with `lastUpdatedOn`.

## Next Steps

- Expand `config/companies.yaml` to additional OTT/audio competitors (e.g., JioHotstar, Amazon Prime, YouTube Premium).
- Add Play Store & App Store user review sentiment tracking.
- Plot multi-month price history charts in Looker Studio / Streamlit.
- Detect A/B pricing experiments across user-agent/cookie variants.
