"""Common data models for competitor tracking."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Optional


@dataclass
class CompetitorItem:
    """Normalized record collected from any competitor source."""

    company: str
    source_type: str  # e.g. "pricing", "rss", "play_store", "app_store"
    item_id: str
    title: str
    content: str
    url: str = ""
    published_at: Optional[str] = None
    collected_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class DetectedChange:
    """Represents a new or modified item detected compared to stored state."""

    company: str
    source_type: str
    item_id: str
    change_type: str  # "added", "updated"
    title: str
    previous_content: Optional[str]
    current_content: str
    url: str = ""
    detected_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    summary: Optional[str] = None

