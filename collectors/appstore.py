"""App store release collector for Google Play Store and Apple App Store."""

from typing import Any, Dict, Optional

from google_play_scraper import app as gp_app

from collectors.common import fetch_url, polite_delay, save_raw_snapshot
from core.schema import (
    CollectorResult,
    CompetitorRecord,
    ScrapeLogEntry,
    compute_raw_hash,
)


def _format_play_store_version(data: Dict[str, Any]) -> str:
    version = str(data.get("version") or "").strip()
    last_updated = str(data.get("lastUpdatedOn") or "").strip()
    if version.lower() == "varies with device" and last_updated:
        return f"{version} ({last_updated})"
    return version or last_updated or "unknown"


def collect_appstore(
    company_cfg: Dict[str, Any],
    settings: Optional[Dict[str, Any]] = None,
) -> CollectorResult:
    """Collect latest Play Store and iOS App Store releases."""
    result = CollectorResult()
    cfg = company_cfg.get("appstore") or {}
    company = company_cfg["name"]
    slug = company_cfg.get("slug", company.lower())
    country = cfg.get("country", "in")

    play_id = cfg.get("play_store_id")
    if play_id:
        play_url = f"https://play.google.com/store/apps/details?id={play_id}&hl=en&gl={country}"
        try:
            data = gp_app(play_id, lang="en", country=country)
            polite_delay(settings)
            snapshot_path = save_raw_snapshot(
                slug, "app_release_play", data, ext="json", settings=settings
            )
            version_str = _format_play_store_version(data)
            notes = str(data.get("recentChanges") or "").strip()
            last_updated = str(data.get("lastUpdatedOn") or "").strip()

            result.records.append(
                CompetitorRecord(
                    company=company,
                    signal_type="app_release",
                    item_name="Android (Play Store)",
                    value=version_str,
                    currency=None,
                    url=data.get("url") or play_url,
                    raw_hash=compute_raw_hash(f"{play_id}|{version_str}|{notes}"),
                    metadata={
                        "store": "Google Play",
                        "release_date": last_updated,
                        "release_notes": notes,
                        "rating": round(float(data["score"]), 2) if data.get("score") is not None else None,
                        "rating_count": data.get("ratings"),
                    },
                )
            )
            result.logs.append(
                ScrapeLogEntry(
                    company=company,
                    signal_type="app_release",
                    url=play_url,
                    status="success",
                    items_count=1,
                    snapshot_path=snapshot_path,
                )
            )
        except Exception as exc:
            result.logs.append(
                ScrapeLogEntry(
                    company=company,
                    signal_type="app_release",
                    url=play_url,
                    status="failure",
                    items_count=0,
                    error_message=str(exc),
                )
            )

    apple_id = cfg.get("app_store_id")
    if apple_id:
        lookup_url = f"https://itunes.apple.com/lookup?id={apple_id}&country={country}"
        try:
            resp = fetch_url(
                "https://itunes.apple.com/lookup",
                settings=settings,
                params={"id": apple_id, "country": country},
            )
            payload = resp.json()
            snapshot_path = save_raw_snapshot(
                slug, "app_release_ios", payload, ext="json", settings=settings
            )
            results = payload.get("results", [])
            if not results:
                result.logs.append(
                    ScrapeLogEntry(
                        company=company,
                        signal_type="app_release",
                        url=lookup_url,
                        status="failure",
                        items_count=0,
                        error_message="iTunes Lookup API returned empty results",
                        snapshot_path=snapshot_path,
                    )
                )
            else:
                app_info = results[0]
                version_str = str(app_info.get("version") or "unknown").strip()
                notes = str(app_info.get("releaseNotes") or "").strip()
                release_date = str(
                    app_info.get("currentVersionReleaseDate") or ""
                ).strip()
                track_url = str(app_info.get("trackViewUrl") or lookup_url)

                result.records.append(
                    CompetitorRecord(
                        company=company,
                        signal_type="app_release",
                        item_name="iOS (App Store)",
                        value=version_str,
                        currency=None,
                        url=track_url,
                        raw_hash=compute_raw_hash(f"{apple_id}|{version_str}|{notes}"),
                        metadata={
                            "store": "Apple App Store",
                            "release_date": release_date,
                            "release_notes": notes,
                            "rating": (
                                round(float(app_info["averageUserRating"]), 2)
                                if app_info.get("averageUserRating") is not None
                                else None
                            ),
                            "rating_count": app_info.get("userRatingCount"),
                        },
                    )
                )
                result.logs.append(
                    ScrapeLogEntry(
                        company=company,
                        signal_type="app_release",
                        url=lookup_url,
                        status="success",
                        items_count=1,
                        snapshot_path=snapshot_path,
                    )
                )
        except Exception as exc:
            result.logs.append(
                ScrapeLogEntry(
                    company=company,
                    signal_type="app_release",
                    url=lookup_url,
                    status="failure",
                    items_count=0,
                    error_message=str(exc),
                )
            )

    return result
