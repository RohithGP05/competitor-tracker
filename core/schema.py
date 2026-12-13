"""Common data models for the competitor-tracker pipeline."""

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def compute_raw_hash(payload: str) -> str:
    """Compute a deterministic SHA-256 hex digest for raw content."""
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass
class CompetitorRecord:
    """Canonical record emitted by every collector.

    Shape:
        company | signal_type | item_name | value | currency | url | captured_at | raw_hash
    """

    company: str
    signal_type: str  # "pricing", "news", "app_release"
    item_name: str
    value: str
    currency: Optional[str] = None
    url: str = ""
    captured_at: str = field(default_factory=utc_now_iso)
    raw_hash: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.raw_hash:
            self.raw_hash = compute_raw_hash(
                f"{self.company}|{self.signal_type}|{self.item_name}|{self.value}|{self.url}"
            )


@dataclass
class ScrapeLogEntry:
    """Audit record for each collector execution."""

    company: str
    signal_type: str
    url: str
    status: str  # "success" or "failure"
    items_count: int = 0
    error_message: Optional[str] = None
    snapshot_path: Optional[str] = None
    logged_at: str = field(default_factory=utc_now_iso)


@dataclass
class CollectorResult:
    """Unified return value for all collectors."""

    records: List[CompetitorRecord] = field(default_factory=list)
    logs: List[ScrapeLogEntry] = field(default_factory=list)


@dataclass
class DetectedChange:
    """Detected change or system alert produced by the diff engine."""

    company: str
    signal_type: str
    item_name: str
    change_type: str  # price_change, promo_change, new_plan, removed_plan, new_news_item, new_app_version, rating_shift, scrape_failure
    old_value: Optional[str]
    new_value: Optional[str]
    currency: Optional[str]
    url: str
    severity: str  # High, Medium, Low, Alert
    context: Dict[str, Any] = field(default_factory=dict)
    detected_at: str = field(default_factory=utc_now_iso)
    summary: Optional[str] = None
    why_it_matters: Optional[str] = None
    insight_source: Optional[str] = None
    alerted_at: Optional[str] = None
    is_simulated: bool = False
    db_id: Optional[int] = None
