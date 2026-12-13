"""SQLite persistence layer for snapshots, observations, changes, and scrape logs."""

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from core.schema import CompetitorRecord, DetectedChange, ScrapeLogEntry, utc_now_iso


class Storage:
    """SQLite store managing `snapshots`, `observations`, `changes`, and `scrape_log`."""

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

                CREATE TABLE IF NOT EXISTS observations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    company TEXT NOT NULL,
                    signal_type TEXT NOT NULL,
                    item_name TEXT NOT NULL,
                    value TEXT NOT NULL,
                    currency TEXT,
                    metadata_json TEXT,
                    observed_at TEXT NOT NULL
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
                    insight_source TEXT,
                    alerted_at TEXT,
                    is_simulated INTEGER NOT NULL DEFAULT 0,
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
            existing_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(changes)").fetchall()
            }
            for col_name, col_def in (
                ("insight_source", "TEXT"),
                ("alerted_at", "TEXT"),
                ("is_simulated", "INTEGER NOT NULL DEFAULT 0"),
            ):
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE changes ADD COLUMN {col_name} {col_def}")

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

    def append_observation(self, record: CompetitorRecord) -> None:
        """Append an immutable historical observation for trend charts & rolling baselines."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO observations (
                    company, signal_type, item_name, value, currency, metadata_json, observed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.company,
                    record.signal_type,
                    record.item_name,
                    record.value,
                    record.currency,
                    json.dumps(record.metadata),
                    record.captured_at,
                ),
            )

    def get_rolling_observation_baseline(
        self, company: str, signal_type: str, item_name: str, days: int = 30
    ) -> Optional[Dict]:
        """Return the earliest observation within the last `days` days for rolling comparison."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT value, metadata_json, observed_at
                FROM observations
                WHERE company = ? AND signal_type = ? AND item_name = ? AND observed_at >= ?
                ORDER BY observed_at ASC, id ASC
                LIMIT 1
                """,
                (company, signal_type, item_name, cutoff),
            ).fetchone()
        if not row:
            return None
        return {
            "value": row["value"],
            "metadata": json.loads(row["metadata_json"] or "{}"),
            "observed_at": row["observed_at"],
        }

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

    def save_change(self, change: DetectedChange) -> int:
        """Append a detected change to `changes` and return its row id."""
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO changes (
                    company, signal_type, item_name, change_type, old_value,
                    new_value, currency, url, severity, summary, why_it_matters,
                    insight_source, alerted_at, is_simulated, detected_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    change.insight_source,
                    change.alerted_at,
                    1 if change.is_simulated else 0,
                    change.detected_at,
                ),
            )
            change.db_id = cur.lastrowid
            return int(cur.lastrowid)

    def get_unalerted_changes(
        self, severities: Iterable[str] = ("High", "Alert")
    ) -> List[DetectedChange]:
        """Fetch real (non-simulated) changes that have not been alerted yet."""
        sev_list = list(severities)
        placeholders = ",".join("?" for _ in sev_list)
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT id, company, signal_type, item_name, change_type, old_value,
                       new_value, currency, url, severity, summary, why_it_matters,
                       insight_source, alerted_at, is_simulated, detected_at
                FROM changes
                WHERE alerted_at IS NULL AND is_simulated = 0 AND severity IN ({placeholders})
                ORDER BY id ASC
                """,
                sev_list,
            ).fetchall()
        return [
            DetectedChange(
                db_id=row["id"],
                company=row["company"],
                signal_type=row["signal_type"],
                item_name=row["item_name"],
                change_type=row["change_type"],
                old_value=row["old_value"],
                new_value=row["new_value"],
                currency=row["currency"],
                url=row["url"],
                severity=row["severity"],
                summary=row["summary"],
                why_it_matters=row["why_it_matters"],
                insight_source=row["insight_source"],
                alerted_at=row["alerted_at"],
                is_simulated=bool(row["is_simulated"]),
                detected_at=row["detected_at"],
            )
            for row in rows
        ]

    def mark_changes_alerted(self, change_ids: Iterable[int]) -> None:
        """Mark change rows as successfully alerted."""
        ids = [cid for cid in change_ids if cid is not None]
        if not ids:
            return
        now = utc_now_iso()
        placeholders = ",".join("?" for _ in ids)
        with self._connect() as conn:
            conn.execute(
                f"UPDATE changes SET alerted_at = ? WHERE id IN ({placeholders})",
                [now, *ids],
            )

    def has_recent_change(
        self,
        company: str,
        signal_type: str,
        item_name: str,
        change_type: str,
        days: int = 7,
    ) -> bool:
        """Return True if a non-simulated matching change occurred within `days` days."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT 1 FROM changes
                WHERE company = ? AND signal_type = ? AND item_name = ?
                  AND change_type = ? AND is_simulated = 0 AND detected_at >= ?
                LIMIT 1
                """,
                (company, signal_type, item_name, change_type, cutoff),
            ).fetchone()
        return row is not None

    def get_last_scrape_status(
        self, company: str, signal_type: str, url: str
    ) -> Optional[str]:
        """Return the most recent logged status ('success' or 'failure') for a collector target."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT status FROM scrape_log
                WHERE company = ? AND signal_type = ? AND url = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (company, signal_type, url),
            ).fetchone()
        return row["status"] if row else None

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
        """Fetch real (non-simulated) changes from the past `days` days."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT company, signal_type, item_name, change_type, old_value,
                       new_value, currency, url, severity, summary, why_it_matters,
                       insight_source, detected_at
                FROM changes
                WHERE detected_at >= ? AND is_simulated = 0
                ORDER BY detected_at DESC
                """,
                (cutoff,),
            ).fetchall()
        return [dict(row) for row in rows]
