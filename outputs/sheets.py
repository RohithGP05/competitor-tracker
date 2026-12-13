"""Google Sheets sync & styling across Current Pricing, Change Log, News, and App Releases tabs."""

import json
import os
import re
from typing import List

import gspread

from core.schema import CompetitorRecord, DetectedChange
from core.storage import Storage

TAB_HEADERS = {
    "Current Pricing": [
        "Company",
        "Plan",
        "Price",
        "Currency",
        "Billing Period",
        "URL",
        "Captured At",
    ],
    "Change Log": [
        "Detected At",
        "Company",
        "Signal Type",
        "Change Type",
        "Item",
        "Old Value",
        "New Value",
        "Currency",
        "Severity",
        "Summary",
        "Why It Matters",
        "URL",
    ],
    "News": ["Captured At", "Company", "Title", "Published", "URL"],
    "App Releases": [
        "Captured At",
        "Company",
        "Platform",
        "Version",
        "Release Date",
        "Release Notes",
        "URL",
    ],
}

HEADER_STYLE = {
    "backgroundColor": {"red": 0.12, "green": 0.16, "blue": 0.23},
    "textFormat": {
        "foregroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0},
        "bold": True,
    },
}


def _get_gspread_client() -> gspread.Client:
    raw_json = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON")
    if raw_json:
        return gspread.service_account_from_dict(json.loads(raw_json))

    sa_file = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "service_account.json")
    return gspread.service_account(filename=sa_file)


def _style_worksheet_header(ws: gspread.Worksheet, col_count: int) -> None:
    """Freeze row 1 and apply dark slate executive header formatting."""
    try:
        end_col = chr(ord("A") + col_count - 1)
        ws.freeze(rows=1)
        ws.format(f"A1:{end_col}1", HEADER_STYLE)
    except Exception:
        # Formatting failures should never block data synchronization
        pass


def _get_or_create_worksheet(
    spreadsheet: gspread.Spreadsheet, title: str, headers: List[str]
) -> gspread.Worksheet:
    try:
        ws = spreadsheet.worksheet(title)
    except gspread.WorksheetNotFound:
        ws = spreadsheet.add_worksheet(title=title, rows=1000, cols=len(headers))
        ws.append_row(headers, value_input_option="USER_ENTERED")
        _style_worksheet_header(ws, len(headers))
        return ws

    existing_values = ws.get_all_values()
    if not existing_values:
        ws.append_row(headers, value_input_option="USER_ENTERED")
    _style_worksheet_header(ws, len(headers))
    return ws


def _normalize_spreadsheet_id(raw_value: str) -> str:
    """Extract spreadsheet key whether user provides a raw ID or full Sheets URL."""
    cleaned = raw_value.strip()
    match = re.search(r"/spreadsheets/d/([a-zA-Z0-9-_]+)", cleaned)
    if match:
        return match.group(1)
    return cleaned


def sync_to_sheets(
    storage: Storage,
    changes: List[DetectedChange],
    records: List[CompetitorRecord],
) -> bool:
    """Sync Current Pricing, Change Log, News, and App Releases to Google Sheets."""
    raw_spreadsheet_id = os.getenv("GOOGLE_SHEETS_SPREADSHEET_ID")
    if not raw_spreadsheet_id:
        return False

    spreadsheet_id = _normalize_spreadsheet_id(raw_spreadsheet_id)
    client = _get_gspread_client()
    spreadsheet = client.open_by_key(spreadsheet_id)

    pricing_ws = _get_or_create_worksheet(
        spreadsheet, "Current Pricing", TAB_HEADERS["Current Pricing"]
    )
    pricing_snaps = storage.get_all_snapshots(signal_type="pricing")
    pricing_rows = [TAB_HEADERS["Current Pricing"]]
    for snap in pricing_snaps:
        pricing_rows.append(
            [
                snap.company,
                snap.item_name,
                snap.value,
                snap.currency or "",
                str(snap.metadata.get("billing_period", "")),
                snap.url,
                snap.captured_at,
            ]
        )
    pricing_ws.clear()
    pricing_ws.update("A1", pricing_rows, value_input_option="USER_ENTERED")
    _style_worksheet_header(pricing_ws, len(TAB_HEADERS["Current Pricing"]))

    if changes:
        changelog_ws = _get_or_create_worksheet(
            spreadsheet, "Change Log", TAB_HEADERS["Change Log"]
        )
        changelog_rows = [
            [
                c.detected_at,
                c.company,
                c.signal_type,
                c.change_type,
                c.item_name,
                c.old_value or "",
                c.new_value or "",
                c.currency or "",
                c.severity,
                c.summary or "",
                c.why_it_matters or "",
                c.url,
            ]
            for c in changes
        ]
        changelog_ws.append_rows(changelog_rows, value_input_option="USER_ENTERED")

    new_news_keys = {
        (c.company, c.item_name)
        for c in changes
        if c.change_type == "new_news_item"
    }
    news_rows = [
        [
            r.captured_at,
            r.company,
            r.item_name,
            str(r.metadata.get("published_at") or r.value),
            r.url,
        ]
        for r in records
        if r.signal_type == "news" and (r.company, r.item_name) in new_news_keys
    ]
    if news_rows:
        news_ws = _get_or_create_worksheet(spreadsheet, "News", TAB_HEADERS["News"])
        news_ws.append_rows(news_rows, value_input_option="USER_ENTERED")

    new_app_keys = {
        (c.company, c.item_name)
        for c in changes
        if c.change_type == "new_app_version"
    }
    app_rows = [
        [
            r.captured_at,
            r.company,
            r.item_name,
            r.value,
            str(r.metadata.get("release_date", "")),
            str(r.metadata.get("release_notes", ""))[:500],
            r.url,
        ]
        for r in records
        if r.signal_type == "app_release" and (r.company, r.item_name) in new_app_keys
    ]
    if app_rows:
        app_ws = _get_or_create_worksheet(
            spreadsheet, "App Releases", TAB_HEADERS["App Releases"]
        )
        app_ws.append_rows(app_rows, value_input_option="USER_ENTERED")

    return True
