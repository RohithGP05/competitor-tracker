"""RSS/Atom collector for competitor newsrooms and blogs."""

from typing import Any, Dict, List

import feedparser

from core.schema import CompetitorItem


def collect_rss(company_cfg: Dict[str, Any]) -> List[CompetitorItem]:
    """Collect recent RSS/Atom entries for a configured company."""
    rss_cfg = company_cfg.get("rss") or {}
    feeds = rss_cfg.get("feeds") or []
    company_name = company_cfg["name"]

    items: List[CompetitorItem] = []
    for feed_url in feeds:
        parsed = feedparser.parse(feed_url)
        for entry in parsed.entries:
            item_id = entry.get("id") or entry.get("link") or entry.get("title", "")
            items.append(
                CompetitorItem(
                    company=company_name,
                    source_type="rss",
                    item_id=item_id,
                    title=entry.get("title", "Untitled"),
                    content=entry.get("summary", ""),
                    url=entry.get("link", feed_url),
                    published_at=entry.get("published"),
                )
            )
    return items

