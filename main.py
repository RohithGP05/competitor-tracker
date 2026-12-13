"""Entrypoint for the competitor-tracker pipeline."""

import os
from pathlib import Path
from typing import Any, Dict, List

import yaml
from dotenv import load_dotenv

from collectors.appstore import collect_appstore
from collectors.pricing import collect_pricing
from collectors.rss import collect_rss
from core.diff import detect_changes
from core.schema import CompetitorItem
from core.storage import Storage
from core.summarizer import summarize_changes
from outputs.alerts import send_alerts
from outputs.sheets import push_to_sheets


def load_config(path: str = "config/companies.yaml") -> List[Dict[str, Any]]:
    """Load competitor definitions from YAML."""
    config_file = Path(path)
    if not config_file.exists():
        return []
    data = yaml.safe_load(config_file.read_text(encoding="utf-8")) or {}
    return data.get("companies") or []


def run() -> None:
    """Execute one full collection, diff, summarization, and alerting cycle."""
    load_dotenv()
    companies = load_config()
    if not companies:
        print("No companies configured in config/companies.yaml. Nothing to run.")
        return

    storage = Storage(os.getenv("SQLITE_DB_PATH", "data/competitor_tracker.db"))
    collected: List[CompetitorItem] = []

    for company_cfg in companies:
        collected.extend(collect_pricing(company_cfg))
        collected.extend(collect_rss(company_cfg))
        collected.extend(collect_appstore(company_cfg))

    changes = detect_changes(collected, storage)
    if changes and os.getenv("ANTHROPIC_API_KEY"):
        changes = summarize_changes(changes)

    for item in collected:
        storage.upsert_snapshot(item)

    if changes:
        push_to_sheets(changes)
        send_alerts(changes)
        print(f"Processed {len(changes)} change(s).")
    else:
        print("No changes detected.")


if __name__ == "__main__":
    run()

