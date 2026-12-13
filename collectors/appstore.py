"""Release notes collector for Google Play Store and Apple App Store."""

from typing import Any, Dict, List

import requests
from google_play_scraper import app as gp_app

from core.schema import CompetitorItem


def collect_appstore(company_cfg: Dict[str, Any]) -> List[CompetitorItem]:
    """Collect release notes from Google Play and Apple App Store."""
    cfg = company_cfg.get("appstore") or {}
    company_name = company_cfg["name"]
    country = cfg.get("country", "us")
    items: List[CompetitorItem] = []

    play_id = cfg.get("play_store_id")
    if play_id:
        data = gp_app(play_id, lang="en", country=country)
        version = data.get("version", "unknown")
        notes = data.get("recentChanges") or ""
        items.append(
            CompetitorItem(
                company=company_name,
                source_type="play_store",
                item_id=f"{play_id}:{version}",
                title=f"{company_name} Android v{version}",
                content=notes,
                url=data.get("url", ""),
                metadata={"version": version, "score": data.get("score")},
            )
        )

    apple_id = cfg.get("app_store_id")
    if apple_id:
        resp = requests.get(
            "https://itunes.apple.com/lookup",
            params={"id": apple_id, "country": country},
            timeout=20,
        )
        resp.raise_for_status()
        results = resp.json().get("results", [])
        if results:
            app_info = results[0]
            version = app_info.get("version", "unknown")
            notes = app_info.get("releaseNotes") or ""
            items.append(
                CompetitorItem(
                    company=company_name,
                    source_type="app_store",
                    item_id=f"{apple_id}:{version}",
                    title=f"{company_name} iOS v{version}",
                    content=notes,
                    url=app_info.get("trackViewUrl", ""),
                    published_at=app_info.get("currentVersionReleaseDate"),
                    metadata={"version": version},
                )
            )

    return items

