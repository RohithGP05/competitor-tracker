"""Change detection comparing fresh snapshots against stored state."""

from typing import List

from core.schema import CompetitorItem, DetectedChange
from core.storage import Storage


def detect_changes(
    items: List[CompetitorItem], storage: Storage
) -> List[DetectedChange]:
    """Compare incoming items against persisted snapshots and return diffs."""
    changes: List[DetectedChange] = []

    for item in items:
        existing = storage.get_snapshot(item.company, item.source_type, item.item_id)
        if existing is None:
            changes.append(
                DetectedChange(
                    company=item.company,
                    source_type=item.source_type,
                    item_id=item.item_id,
                    change_type="added",
                    title=item.title,
                    previous_content=None,
                    current_content=item.content,
                    url=item.url,
                )
            )
        elif existing.content != item.content:
            changes.append(
                DetectedChange(
                    company=item.company,
                    source_type=item.source_type,
                    item_id=item.item_id,
                    change_type="updated",
                    title=item.title,
                    previous_content=existing.content,
                    current_content=item.content,
                    url=item.url,
                )
            )

    return changes

