"""SQLite persistence layer for snapshots, detected changes, and scrape logs."""

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

from core.schema import CompetitorRecord, DetectedChange, ScrapeLogEntry


class Storage:
    """SQLite store managing `snapshots`, `changes`, and `scrape_log` tables."""

    def __init__(self, db_path: str = "data/competitor_tracker.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS snapshots (
                    company TEXT NOT NULL,
                    signal_type TEXT NOT NULL,
                    item_name TEXT NOT NULL,
                    value TEXT NOT NULL,
                    currency TEXT,
                    url TEXT NOT NULL,
                    captured_at TEXT NOT NULL,
                    raw_hash TEXT NOT NULL,
                    metadata_json TEXT,
                    PRIMARY KEY (company, signal_type, item_name)
                );

                CREATE TABLE IF NOT EXISTS changes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    company TEXT NOT NULL,
                    signal_type TEXT NOT NULL,
                    item_name TEXT NOT NULL,
                    change_type TEXT NOT NULL,
                    old_value TEXT,
                    new_value TEXT,
                    currency TEXT,
                    url TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    summary TEXT,
                    why_it_matters TEXT,
                    detected_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS scrape_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    company TEXT NOT NULL,
                    signal_type TEXT NOT NULL,
                    url TEXT NOT NULL,
                    status TEXT NOT NULL,
                    items_count INTEGER NOT NULL DEFAULT 0,
                    error_message TEXT,
                    snapshot_path TEXT,
                    logged_at TEXT NOT NULL
                );
                """
            )

    def _row_to_record(self, row: sqlite3.Row) -> CompetitorRecord:
        return CompetitorRecord(
            company=row["company"],
            signal_type=row["signal_type"],
            item_name=row["item_name"],
            value=row["value"],
            currency=row["currency"],
            url=row["url"],
            captured_at=row["captured_at"],
            raw_hash=row["raw_hash"],
            metadata=json.loads(row["metadata_json"] or "{}"),
        )

    def get_snapshot(
        self, company: str, signal_type: str, item_name: str
    ) -> Optional[CompetitorRecord]:
        """Fetch a single stored snapshot record."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT company, signal_type, item_name, value, currency,
                       url, captured_at, raw_hash, metadata_json
                FROM snapshots
                WHERE company = ? AND signal_type = ? AND item_name = ?
                """,
                (company, signal_type, item_name),
            ).fetchone()
        return self._row_to_record(row) if row else None

    def get_snapshots_by_company_signal(
        self, company: str, signal_type: str
    ) -> Dict[str, CompetitorRecord]:
        """Return `{item_name: CompetitorRecord}` for a company and signal_type."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT company, signal_type, item_name, value, currency,
                       url, captured_at, raw_hash, metadata_json
                FROM snapshots
                WHERE company = ? AND signal_type = ?
                ORDER BY item_name
                """,
                (company, signal_type),
            ).fetchall()
        return {row["item_name"]: self._row_to_record(row) for row in rows}

    def get_all_snapshots(
        self, signal_type: Optional[str] = None
    ) -> List[CompetitorRecord]:
        """Return all current snapshots, optionally filtered by signal_type."""
        query = (
            "SELECT company, signal_type, item_name, value, currency, "
            "url, captured_at, raw_hash, metadata_json FROM snapshots"
        )
        params: tuple = ()
        if signal_type:
            query += " WHERE signal_type = ?"
            params = (signal_type,)
        query += " ORDER BY company, signal_type, item_name"

        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [self._row_to_record(row) for row in rows]

    def upsert_snapshot(self, record: CompetitorRecord) -> None:
        """Insert or update the current snapshot for an item."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO snapshots (
                    company, signal_type, item_name, value, currency,
                    url, captured_at, raw_hash, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(company, signal_type, item_name) DO UPDATE SET
                    value = excluded.value,
                    currency = excluded.currency,
                    url = excluded.url,
                    captured_at = excluded.captured_at,
                    raw_hash = excluded.raw_hash,
                    metadata_json = excluded.metadata_json
                """,
                (
                    record.company,
                    record.signal_type,
                    record.item_name,
                    record.value,
                    record.currency,
                    record.url,
                    record.captured_at,
                    record.raw_hash,
                    json.dumps(record.metadata),
                ),
            )

    def delete_snapshot(self, company: str, signal_type: str, item_name: str) -> None:
        """Remove a snapshot (used when a pricing plan is retired)."""
        with self._connect() as conn:
            conn.execute(
                """
                DELETE FROM snapshots
                WHERE company = ? AND signal_type = ? AND item_name = ?
                """,
                (company, signal_type, item_name),
            )

    def save_change(self, change: DetectedChange) -> None:
        """Append a detected change to the `changes` history table."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO changes (
                    company, signal_type, item_name, change_type, old_value,
                    new_value, currency, url, severity, summary, why_it_matters, detected_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    change.company,
                    change.signal_type,
                    change.item_name,
                    change.change_type,
                    change.old_value,
                    change.new_value,
                    change.currency,
                    change.url,
                    change.severity,
                    change.summary,
                    change.why_it_matters,
                    change.detected_at,
                ),
            )

    def log_scrape(self, entry: ScrapeLogEntry) -> None:
        """Record a collector execution in `scrape_log`."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO scrape_log (
                    company, signal_type, url, status, items_count,
                    error_message, snapshot_path, logged_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry.company,
                    entry.signal_type,
                    entry.url,
                    entry.status,
                    entry.items_count,
                    entry.error_message,
                    entry.snapshot_path,
                    entry.logged_at,
                ),
            )

    def get_recent_changes(self, days: int = 7) -> List[Dict[str, Optional[str]]]:
        """Fetch changes from the past `days` days."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT company, signal_type, item_name, change_type, old_value,
                       new_value, currency, url, severity, summary, why_it_matters, detected_at
                FROM changes
                WHERE detected_at >= ?
                ORDER BY detected_at DESC
                """,
                (cutoff,),
            ).fetchall()
        return [dict(row) for row in rows]
