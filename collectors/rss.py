"""RSS/Atom collector for competitor newsrooms and blogs."""

from typing import Any, Dict, List, Optional

import feedparser

from collectors.common import fetch_url, save_raw_snapshot
from core.schema import (
    CollectorResult,
    CompetitorRecord,
    ScrapeLogEntry,
    compute_raw_hash,
)


def collect_rss(
    company_cfg: Dict[str, Any],
    settings: Optional[Dict[str, Any]] = None,
    max_entries: int = 10,
) -> CollectorResult:
    """Collect recent newsroom entries via feedparser."""
    result = CollectorResult()
    rss_cfg = company_cfg.get("rss") or {}
    feeds: List[str] = rss_cfg.get("feeds") or []
    company = company_cfg["name"]
    slug = company_cfg.get("slug", company.lower())

    for feed_url in feeds:
        try:
            resp = fetch_url(feed_url, settings=settings)
            snapshot_path = save_raw_snapshot(
                slug, "news", resp.text, ext="xml", settings=settings
            )
            parsed = feedparser.parse(resp.content)
            entries = parsed.entries[:max_entries]

            if not entries:
                result.logs.append(
                    ScrapeLogEntry(
                        company=company,
                        signal_type="news",
                        url=feed_url,
                        status="failure",
                        items_count=0,
                        error_message="RSS feed returned zero entries",
                        snapshot_path=snapshot_path,
                    )
                )
                continue

            for entry in entries:
                title = (entry.get("title") or "Untitled").strip()
                link = (entry.get("link") or feed_url).strip()
                published = (entry.get("published") or entry.get("updated") or "").strip()
                summary = (entry.get("summary") or "").strip()
                result.records.append(
                    CompetitorRecord(
                        company=company,
                        signal_type="news",
                        item_name=title,
                        value=published or link,
                        currency=None,
                        url=link,
                        raw_hash=compute_raw_hash(f"{title}|{link}|{published}"),
                        metadata={"published_at": published, "summary": summary[:400]},
                    )
                )

            result.logs.append(
                ScrapeLogEntry(
                    company=company,
                    signal_type="news",
                    url=feed_url,
                    status="success",
                    items_count=len(entries),
                    snapshot_path=snapshot_path,
                )
            )
        except Exception as exc:
            result.logs.append(
                ScrapeLogEntry(
                    company=company,
                    signal_type="news",
                    url=feed_url,
                    status="failure",
                    items_count=0,
                    error_message=str(exc),
                )
            )

    return result
