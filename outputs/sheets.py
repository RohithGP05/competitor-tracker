"""Push detected competitor changes to Google Sheets."""

import json
import os
from typing import List

import gspread

from core.schema import DetectedChange


def _get_gspread_client() -> gspread.Client:
    raw_json = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON")
    if raw_json:
        return gspread.service_account_from_dict(json.loads(raw_json))

    sa_file = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "service_account.json")
    return gspread.service_account(filename=sa_file)


def push_to_sheets(changes: List[DetectedChange]) -> None:
    """Append detected changes to the configured Google Sheet."""
    spreadsheet_id = os.getenv("GOOGLE_SHEETS_SPREADSHEET_ID")
    if not spreadsheet_id or not changes:
        return

    client = _get_gspread_client()
    sheet = client.open_by_key(spreadsheet_id).sheet1
    rows = [
        [
            c.detected_at,
            c.company,
            c.source_type,
            c.change_type,
            c.title,
            c.summary or c.current_content[:500],
            c.url,
        ]
        for c in changes
    ]
    sheet.append_rows(rows, value_input_option="USER_ENTERED")

