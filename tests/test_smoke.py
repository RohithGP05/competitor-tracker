"""Phase 0 smoke tests for imports, schema, storage, and diffing."""

from pathlib import Path

from core.diff import detect_changes
from core.schema import CompetitorItem
from core.storage import Storage


def test_package_imports() -> None:
    import collectors.appstore  # noqa: F401
    import collectors.pricing  # noqa: F401
    import collectors.rss  # noqa: F401
    import core.summarizer  # noqa: F401
    import main  # noqa: F401
    import outputs.alerts  # noqa: F401
    import outputs.sheets  # noqa: F401


def test_storage_and_diff_roundtrip(tmp_path: Path) -> None:
    storage = Storage(str(tmp_path / "test.db"))
    item = CompetitorItem(
        company="Acme",
        source_type="pricing",
        item_id="https://acme.test/pricing",
        title="Acme Pricing",
        content="Pro: $20/mo",
        url="https://acme.test/pricing",
    )

    first_changes = detect_changes([item], storage)
    assert len(first_changes) == 1
    assert first_changes[0].change_type == "added"

    storage.upsert_snapshot(item)
    assert detect_changes([item], storage) == []

    updated = CompetitorItem(
        company="Acme",
        source_type="pricing",
        item_id="https://acme.test/pricing",
        title="Acme Pricing",
        content="Pro: $25/mo",
        url="https://acme.test/pricing",
    )
    second_changes = detect_changes([updated], storage)
    assert len(second_changes) == 1
    assert second_changes[0].change_type == "updated"

