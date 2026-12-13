"""Entrypoint for the competitor-tracker pipeline."""

import argparse
import os
from pathlib import Path
from typing import Any, Dict, List, Tuple

import yaml
from dotenv import load_dotenv

from collectors.appstore import collect_appstore
from collectors.pricing import collect_pricing
from collectors.rss import collect_rss
from core.diff import detect_changes
from core.schema import CompetitorRecord, ScrapeLogEntry
from core.storage import Storage
from core.summarizer import enrich_changes_with_insights, generate_weekly_digest
from outputs.alerts import send_alerts, send_slack_alert, send_telegram_alert
from outputs.sheets import sync_to_sheets


def load_config(
    path: str = "config/companies.yaml",
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Load global settings and competitor definitions from YAML."""
    config_file = Path(path)
    if not config_file.exists():
        return {}, []
    data = yaml.safe_load(config_file.read_text(encoding="utf-8")) or {}
    return data.get("settings") or {}, data.get("companies") or []


def seed_demo_snapshot(storage: Storage) -> None:
    """Seed a simulated older Spotify price so live collection triggers a demo alert."""
    demo_record = CompetitorRecord(
        company="Spotify",
        signal_type="pricing",
        item_name="Premium Standard",
        value="119",
        currency="INR",
        url="https://www.spotify.com/in-en/premium/",
        captured_at="2026-12-01T00:00:00+00:00",
        metadata={"billing_period": "month", "simulated_demo": True},
    )
    storage.upsert_snapshot(demo_record)
    print(
        "[SIMULATED DEMO] Seeded previous snapshot: Spotify | Premium Standard = 119 INR"
    )


def run(config_path: str = "config/companies.yaml", demo: bool = False, weekly_digest: bool = False) -> None:
    """Execute collection, diffing, LLM summarization, persistence, and outputs."""
    load_dotenv()
    settings, companies = load_config(config_path)
    storage = Storage(os.getenv("SQLITE_DB_PATH", "data/competitor_tracker.db"))

    if weekly_digest:
        digest = generate_weekly_digest(storage)
        print(digest)
        send_telegram_alert(digest)
        send_slack_alert(digest)
        return

    if not companies:
        print(f"No companies configured in {config_path}. Nothing to run.")
        return

    if demo:
        seed_demo_snapshot(storage)

    all_records: List[CompetitorRecord] = []
    all_logs: List[ScrapeLogEntry] = []

    for company_cfg in companies:
        for collector in (collect_rss, collect_appstore, collect_pricing):
            res = collector(company_cfg, settings=settings)
            all_records.extend(res.records)
            all_logs.extend(res.logs)

    for entry in all_logs:
        storage.log_scrape(entry)

    changes = detect_changes(all_records, all_logs, storage)
    if changes:
        changes = enrich_changes_with_insights(changes)
        if demo:
            for change in changes:
                if change.company == "Spotify" and change.item_name == "Premium Standard":
                    change.summary = f"[SIMULATED DEMO] {change.summary or ''}".strip()

        for change in changes:
            storage.save_change(change)

    # Update snapshots for all successfully collected records and clean up retired plans
    for record in all_records:
        storage.upsert_snapshot(record)
    for change in changes:
        if change.change_type == "removed_plan":
            storage.delete_snapshot(change.company, change.signal_type, change.item_name)

    sheets_synced = sync_to_sheets(storage, changes, all_records)
    alert_message = send_alerts(changes)

    print(
        f"Collected {len(all_records)} record(s) across {len(all_logs)} collector run(s); "
        f"detected {len(changes)} change(s). Sheets synced: {sheets_synced}."
    )
    if changes:
        for c in changes:
            print(
                f"  - [{c.severity}] {c.company} | {c.change_type} | {c.item_name}: "
                f"{c.old_value} -> {c.new_value} | {c.summary}"
            )
    else:
        print("No changes detected.")

    if alert_message:
        print("\n--- Dispatched Alert Payload ---\n" + alert_message)


def main() -> None:
    parser = argparse.ArgumentParser(description="Competitor Intelligence Tracker")
    parser.add_argument(
        "--config",
        default="config/companies.yaml",
        help="Path to companies YAML configuration",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Seed a simulated older Spotify price to demonstrate live change detection and alerting",
    )
    parser.add_argument(
        "--weekly-digest",
        action="store_true",
        help="Generate and send a 7-day competitive digest",
    )
    args = parser.parse_args()
    run(config_path=args.config, demo=args.demo, weekly_digest=args.weekly_digest)


if __name__ == "__main__":
    main()
