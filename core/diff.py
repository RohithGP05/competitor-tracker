"""Diff engine implementing baseline mode, numeric pricing, guards, promos, and rolling ratings."""

import re
from typing import Dict, List, Optional, Set

from core.schema import CompetitorRecord, DetectedChange, ScrapeLogEntry
from core.storage import Storage

FEATURE_KEYWORD_RE = re.compile(
    r"\b(?:feature|introducing|redesign|offline|download|spatial|lossless|4k|hdr|playlist|dark\s+mode|car\s+mode)\b",
    re.IGNORECASE,
)


def _app_release_severity(release_notes: str) -> str:
    if FEATURE_KEYWORD_RE.search(release_notes or ""):
        return "Medium"
    return "Low"


def _parse_number(val: Optional[str]) -> Optional[float]:
    if val is None:
        return None
    try:
        return float(str(val).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _prices_equal(old_value: Optional[str], new_value: Optional[str]) -> bool:
    old_num = _parse_number(old_value)
    new_num = _parse_number(new_value)
    if old_num is not None and new_num is not None:
        return abs(old_num - new_num) < 1e-6
    return str(old_value).strip() == str(new_value).strip()


def _compute_price_delta(
    old_value: str, new_value: str, currency: Optional[str]
) -> Dict[str, str]:
    """Return numeric and percentage change metadata for a price change."""
    old_num = _parse_number(old_value)
    new_num = _parse_number(new_value)
    if old_num is None or new_num is None:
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

    # 1. Surface scrape failures only after 2 consecutive failures for the same collector target.
    failed_company_signals: Set[tuple] = set()
    for entry in logs:
        if entry.status == "failure":
            failed_company_signals.add((entry.company, entry.signal_type))
            prev_status = storage.get_last_scrape_status(
                entry.company, entry.signal_type, entry.url
            )
            if prev_status == "failure":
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
                        context={
                            "error": entry.error_message,
                            "items_count": entry.items_count,
                            "consecutive_failures": 2,
                        },
                    )
                )

    grouped: Dict[tuple, List[CompetitorRecord]] = {}
    for rec in records:
        grouped.setdefault((rec.company, rec.signal_type), []).append(rec)

    # 2. Pricing diff with baseline mode, numeric equality, >50% partial-parse guard, and promo diff
    pricing_companies = {c for (c, s) in grouped if s == "pricing"}
    for company in sorted(pricing_companies):
        if (company, "pricing") in failed_company_signals:
            continue

        incoming = {rec.item_name: rec for rec in grouped.get((company, "pricing"), [])}
        if not incoming:
            continue

        existing = storage.get_snapshots_by_company_signal(company, "pricing")
        if not existing:
            # Baseline mode: first run for this company+signal stores silently without alerting.
            continue

        # Partial-parse guard: >50% sudden drop in plan count is treated as suspect parse failure.
        if len(existing) >= 2 and len(incoming) < (len(existing) * 0.5):
            sample_url = next(iter(incoming.values())).url
            changes.append(
                DetectedChange(
                    company=company,
                    signal_type="pricing",
                    item_name="pricing collector",
                    change_type="scrape_failure",
                    old_value=f"{len(existing)} plans",
                    new_value=f"{len(incoming)} plans (partial parse suspected)",
                    currency=None,
                    url=sample_url,
                    severity="Alert",
                    context={
                        "expected_min_plans": len(existing),
                        "parsed_plans": len(incoming),
                    },
                )
            )
            continue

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
            else:
                if not _prices_equal(prev.value, rec.value):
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

                old_promo = str(prev.metadata.get("promo_offer") or "").strip()
                new_promo = str(rec.metadata.get("promo_offer") or "").strip()
                if old_promo != new_promo:
                    changes.append(
                        DetectedChange(
                            company=company,
                            signal_type="pricing",
                            item_name=f"{plan_name} (Promo)",
                            change_type="promo_change",
                            old_value=old_promo or "None",
                            new_value=new_promo or "None",
                            currency=rec.currency or prev.currency,
                            url=rec.url,
                            severity="Medium",
                            context={"plan_name": plan_name},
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

    # 3. News diff with baseline mode
    for (company, signal_type), recs in grouped.items():
        if signal_type != "news":
            continue
        existing = storage.get_snapshots_by_company_signal(company, "news")
        if not existing:
            continue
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

    # 4. App release & rolling 30-day rating shift diff with baseline mode
    for (company, signal_type), recs in grouped.items():
        if signal_type != "app_release":
            continue
        existing = storage.get_snapshots_by_company_signal(company, "app_release")
        if not existing:
            continue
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

            new_rating = rec.metadata.get("rating")
            if isinstance(new_rating, (int, float)):
                rolling = storage.get_rolling_observation_baseline(
                    company, "app_release", rec.item_name, days=30
                )
                baseline_rating = (
                    rolling["metadata"].get("rating")
                    if rolling and isinstance(rolling.get("metadata"), dict)
                    else (prev.metadata.get("rating") if prev else None)
                )
                rating_item_name = f"{rec.item_name} Rating"
                if (
                    isinstance(baseline_rating, (int, float))
                    and abs(new_rating - baseline_rating) >= 0.2
                    and not storage.has_recent_change(
                        company, "app_release", rating_item_name, "rating_shift", days=7
                    )
                ):
                    changes.append(
                        DetectedChange(
                            company=company,
                            signal_type="app_release",
                            item_name=rating_item_name,
                            change_type="rating_shift",
                            old_value=f"{baseline_rating:.2f}",
                            new_value=f"{new_rating:.2f}",
                            currency=None,
                            url=rec.url,
                            severity="Medium",
                            context={
                                "store": rec.metadata.get("store"),
                                "rating_count": rec.metadata.get("rating_count"),
                                "baseline_window_days": 30,
                            },
                        )
                    )

    return changes
