"""SQLite persistence layer for snapshots and detected changes."""

import json
import sqlite3
from pathlib import Path
from typing import Optional

from core.schema import CompetitorItem


class Storage:
    """Lightweight SQLite store for competitor snapshots and change history."""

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
                    source_type TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    url TEXT,
                    published_at TEXT,
                    collected_at TEXT NOT NULL,
                    metadata_json TEXT,
                    PRIMARY KEY (company, source_type, item_id)
                );

                CREATE TABLE IF NOT EXISTS changes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    company TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    change_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    previous_content TEXT,
                    current_content TEXT NOT NULL,
                    url TEXT,
                    detected_at TEXT NOT NULL,
                    summary TEXT
                );
                """
            )

    def get_snapshot(
        self, company: str, source_type: str, item_id: str
    ) -> Optional[CompetitorItem]:
        """Return the latest stored snapshot for an item, or None if unseen."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT company, source_type, item_id, title, content, url,
                       published_at, collected_at, metadata_json
                FROM snapshots
                WHERE company = ? AND source_type = ? AND item_id = ?
                """,
                (company, source_type, item_id),
            ).fetchone()

        if row is None:
            return None

        return CompetitorItem(
            company=row["company"],
            source_type=row["source_type"],
            item_id=row["item_id"],
            title=row["title"],
            content=row["content"],
            url=row["url"] or "",
            published_at=row["published_at"],
            collected_at=row["collected_at"],
            metadata=json.loads(row["metadata_json"] or "{}"),
        )

    def upsert_snapshot(self, item: CompetitorItem) -> None:
        """Insert or update the latest snapshot for an item."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO snapshots (
                    company, source_type, item_id, title, content, url,
                    published_at, collected_at, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(company, source_type, item_id) DO UPDATE SET
                    title = excluded.title,
                    content = excluded.content,
                    url = excluded.url,
                    published_at = excluded.published_at,
                    collected_at = excluded.collected_at,
                    metadata_json = excluded.metadata_json
                """,
                (
                    item.company,
                    item.source_type,
                    item.item_id,
                    item.title,
                    item.content,
                    item.url,
                    item.published_at,
                    item.collected_at,
                    json.dumps(item.metadata),
                ),
            )

