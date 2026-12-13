"""Diff engine implementing pricing, news, app release, and health rules."""

from typing import Dict, List, Set

from core.schema import CompetitorRecord, DetectedChange, ScrapeLogEntry
from core.storage import Storage

FEATURE_KEYWORDS: Set[str] = {
    "feature",
    "new",
    "added",
    "introducing",
    "support",
    "redesign",
    "offline",
    "download",
    "spatial",
    "lossless",
    "4k",
    "hdr",
    "ai",
    "dj",
    "playlist",
    "share",
}


def _app_release_severity(release_notes: str) -> str:
    lowered = (release_notes or "").lower()
    if any(keyword in lowered for keyword in FEATURE_KEYWORDS):
        return "Medium"
    return "Low"


def _compute_price_delta(
    old_value: str, new_value: str, currency: str | None
) -> Dict[str, str]:
    """Return numeric and percentage change metadata for a price change."""
    try:
        old_num = float(str(old_value).replace(",", ""))
        new_num = float(str(new_value).replace(",", ""))
    except (TypeError, ValueError):
        return {}
    diff = new_num - old_num
    sign = "+" if diff > 0 else ""
    curr = f" {currency}" if currency else ""
    amt_str = f"{sign}{diff:g}{curr}"
    if old_num > 0:
        pct = (diff / old_num) * 100.0
        pct_str = f"{sign}{pct:.1f}%"
        return {
            "delta_amount": f"{sign}{diff:g}",
            "delta_pct": pct_str,
            "delta_display": f"{amt_str} ({pct_str})",
        }
    return {"delta_amount": f"{sign}{diff:g}", "delta_display": amt_str}


def detect_changes(
    records: List[CompetitorRecord],
    logs: List[ScrapeLogEntry],
    storage: Storage,
) -> List[DetectedChange]:
    """Compare incoming collector records and scrape logs against SQLite state."""
    changes: List[DetectedChange] = []

    # 1. Surface any collector scrape failures as Alert-severity system health items.
    failed_company_signals: Set[tuple] = set()
    for entry in logs:
        if entry.status == "failure":
            failed_company_signals.add((entry.company, entry.signal_type))
            changes.append(
                DetectedChange(
                    company=entry.company,
                    signal_type=entry.signal_type,
                    item_name=f"{entry.signal_type} collector",
                    change_type="scrape_failure",
                    old_value=None,
                    new_value=entry.error_message or "Empty or failed scrape",
                    currency=None,
                    url=entry.url,
                    severity="Alert",
                    context={"error": entry.error_message, "items_count": entry.items_count},
                )
            )

    # Group incoming records by (company, signal_type)
    grouped: Dict[tuple, List[CompetitorRecord]] = {}
    for rec in records:
        grouped.setdefault((rec.company, rec.signal_type), []).append(rec)

    # 2. Pricing diff (Price change, New plan, Removed plan with zero-plan sanity guard)
    pricing_companies = {
        c for (c, s) in grouped if s == "pricing"
    } | {
        r.company for r in storage.get_all_snapshots(signal_type="pricing")
    }

    for company in sorted(pricing_companies):
        if (company, "pricing") in failed_company_signals:
            # Sanity guard: never treat a failed or empty pricing scrape as removed plans.
            continue

        incoming = {rec.item_name: rec for rec in grouped.get((company, "pricing"), [])}
        if not incoming:
            continue

        existing = storage.get_snapshots_by_company_signal(company, "pricing")

        for plan_name, rec in incoming.items():
            prev = existing.get(plan_name)
            if prev is None:
                changes.append(
                    DetectedChange(
                        company=company,
                        signal_type="pricing",
                        item_name=plan_name,
                        change_type="new_plan",
                        old_value=None,
                        new_value=rec.value,
                        currency=rec.currency,
                        url=rec.url,
                        severity="High",
                        context=rec.metadata,
                    )
                )
            elif prev.value != rec.value:
                delta_meta = _compute_price_delta(
                    prev.value, rec.value, rec.currency or prev.currency
                )
                changes.append(
                    DetectedChange(
                        company=company,
                        signal_type="pricing",
                        item_name=plan_name,
                        change_type="price_change",
                        old_value=prev.value,
                        new_value=rec.value,
                        currency=rec.currency or prev.currency,
                        url=rec.url,
                        severity="High",
                        context={**rec.metadata, **delta_meta},
                    )
                )

        for plan_name, prev in existing.items():
            if plan_name not in incoming:
                changes.append(
                    DetectedChange(
                        company=company,
                        signal_type="pricing",
                        item_name=plan_name,
                        change_type="removed_plan",
                        old_value=prev.value,
                        new_value=None,
                        currency=prev.currency,
                        url=prev.url,
                        severity="High",
                        context={"last_seen_at": prev.captured_at},
                    )
                )

    # 3. News diff (unseen item_name / link)
    for (company, signal_type), recs in grouped.items():
        if signal_type != "news":
            continue
        existing = storage.get_snapshots_by_company_signal(company, "news")
        seen_urls = {r.url for r in existing.values() if r.url}
        for rec in recs:
            if rec.item_name not in existing and (not rec.url or rec.url not in seen_urls):
                changes.append(
                    DetectedChange(
                        company=company,
                        signal_type="news",
                        item_name=rec.item_name,
                        change_type="new_news_item",
                        old_value=None,
                        new_value=rec.value,
                        currency=None,
                        url=rec.url,
                        severity="Medium",
                        context=rec.metadata,
                    )
                )

    # 4. App release & rating shift diff
    for (company, signal_type), recs in grouped.items():
        if signal_type != "app_release":
            continue
        existing = storage.get_snapshots_by_company_signal(company, "app_release")
        for rec in recs:
            prev = existing.get(rec.item_name)
            if prev is None or prev.value != rec.value:
                notes = str(rec.metadata.get("release_notes", ""))
                changes.append(
                    DetectedChange(
                        company=company,
                        signal_type="app_release",
                        item_name=rec.item_name,
                        change_type="new_app_version",
                        old_value=prev.value if prev else None,
                        new_value=rec.value,
                        currency=None,
                        url=rec.url,
                        severity=_app_release_severity(notes),
                        context=rec.metadata,
                    )
                )

            if prev is not None:
                old_rating = prev.metadata.get("rating")
                new_rating = rec.metadata.get("rating")
                if (
                    isinstance(old_rating, (int, float))
                    and isinstance(new_rating, (int, float))
                    and abs(new_rating - old_rating) >= 0.2
                ):
                    changes.append(
                        DetectedChange(
                            company=company,
                            signal_type="app_release",
                            item_name=f"{rec.item_name} Rating",
                            change_type="rating_shift",
                            old_value=f"{old_rating:.2f}",
                            new_value=f"{new_rating:.2f}",
                            currency=None,
                            url=rec.url,
                            severity="Medium",
                            context={
                                "store": rec.metadata.get("store"),
                                "rating_count": rec.metadata.get("rating_count"),
                            },
                        )
                    )

    return changes
