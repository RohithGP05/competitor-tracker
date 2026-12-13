"""Entrypoint for the competitor-tracker pipeline."""

import argparse
import logging
import os
import shutil
import tempfile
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

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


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
    """Seed a simulated older Spotify price into the temporary demo DB."""
    existing = storage.get_snapshot("Spotify", "pricing", "Premium Standard")
    existing_promo = existing.metadata.get("promo_offer", "") if existing else ""
    demo_record = CompetitorRecord(
        company="Spotify",
        signal_type="pricing",
        item_name="Premium Standard",
        value="119",
        currency="INR",
        url="https://www.spotify.com/in-en/premium/",
        captured_at="2026-12-01T00:00:00+00:00",
        metadata={
            "billing_period": "month",
            "promo_offer": existing_promo,
            "simulated_demo": True,
        },
    )
    storage.upsert_snapshot(demo_record)
    print(
        "[SIMULATED DEMO] Seeded previous snapshot in temporary DB: "
        "Spotify | Premium Standard = 119 INR"
    )


def _run_pipeline(
    storage: Storage,
    settings: Dict[str, Any],
    companies: List[Dict[str, Any]],
    demo: bool,
) -> None:
    if demo:
        seed_demo_snapshot(storage)

    all_records: List[CompetitorRecord] = []
    all_logs: List[ScrapeLogEntry] = []

    for company_cfg in companies:
        for collector in (collect_rss, collect_appstore, collect_pricing):
            res = collector(company_cfg, settings=settings)
            all_records.extend(res.records)
            all_logs.extend(res.logs)

    changes = detect_changes(all_records, all_logs, storage)
    for entry in all_logs:
        storage.log_scrape(entry)

    if changes:
        changes = enrich_changes_with_insights(changes)
        for change in changes:
            if demo:
                change.is_simulated = True
                if change.company == "Spotify" and change.item_name == "Premium Standard":
                    change.summary = f"[SIMULATED DEMO] {change.summary or ''}".strip()
            storage.save_change(change)

    for record in all_records:
        storage.upsert_snapshot(record)
        if not demo:
            storage.append_observation(record)
    for change in changes:
        if change.change_type == "removed_plan":
            storage.delete_snapshot(change.company, change.signal_type, change.item_name)

    if demo:
        sheets_synced = False
        delivered, alert_message = send_alerts(changes)
        print(
            "[SIMULATED DEMO] Production DB and Google Sheet untouched "
            f"(alert delivered: {delivered})."
        )
    else:
        sheets_synced = sync_to_sheets(storage, changes, all_records)
        pending = storage.get_unalerted_changes(("High", "Alert"))
        delivered, alert_message = send_alerts(pending)
        if delivered:
            storage.mark_changes_alerted([c.db_id for c in pending])

    print(
        f"Collected {len(all_records)} record(s) across {len(all_logs)} collector run(s); "
        f"detected {len(changes)} change(s). Sheets synced: {sheets_synced}."
    )
    if changes:
        for c in changes:
            print(
                f"  - [{c.severity}] {c.company} | {c.change_type} | {c.item_name}: "
                f"{c.old_value} -> {c.new_value} [{c.insight_source}] | {c.summary}"
            )
    else:
        print("No changes detected.")

    if delivered and alert_message:
        print("\n--- Dispatched Alert Payload ---\n" + alert_message)
    elif alert_message and not delivered:
        print("\nAlert delivery skipped or failed (no channel configured or send errored).")


def run(
    config_path: str = "config/companies.yaml",
    demo: bool = False,
    weekly_digest: bool = False,
) -> None:
    """Execute collection, diffing, LLM summarization, persistence, and outputs."""
    load_dotenv()
    settings, companies = load_config(config_path)
    prod_db_path = Path(os.getenv("SQLITE_DB_PATH", "data/competitor_tracker.db"))

    if weekly_digest:
        storage = Storage(str(prod_db_path))
        digest = generate_weekly_digest(storage)
        print(digest)
        send_telegram_alert(digest)
        send_slack_alert(digest)
        return

    if not companies:
        print(f"No companies configured in {config_path}. Nothing to run.")
        return

    if demo:
        with tempfile.TemporaryDirectory() as tmp_dir:
            demo_db_path = Path(tmp_dir) / "demo.db"
            if prod_db_path.exists():
                shutil.copy2(prod_db_path, demo_db_path)
            _run_pipeline(Storage(str(demo_db_path)), settings, companies, demo=True)
    else:
        _run_pipeline(Storage(str(prod_db_path)), settings, companies, demo=False)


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
        help="Run a simulated Spotify price change against an isolated temporary DB copy",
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
