"""Pricing page scraper using requests/BeautifulSoup or Playwright."""

from typing import Any, Dict, List

import requests
from bs4 import BeautifulSoup

from core.schema import CompetitorItem


def collect_pricing(company_cfg: Dict[str, Any]) -> List[CompetitorItem]:
    """Collect pricing snapshot for a configured company."""
    pricing_cfg = company_cfg.get("pricing") or {}
    url = pricing_cfg.get("url")
    if not url:
        return []

    company_name = company_cfg["name"]
    if pricing_cfg.get("use_playwright"):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(url, wait_until="networkidle", timeout=30000)
            html = page.content()
            browser.close()
    else:
        resp = requests.get(url, timeout=20)
        resp.raise_for_status()
        html = resp.text

    soup = BeautifulSoup(html, "html.parser")
    text = " ".join(soup.get_text(separator=" ").split())

    return [
        CompetitorItem(
            company=company_name,
            source_type="pricing",
            item_id=url,
            title=f"{company_name} Pricing",
            content=text,
            url=url,
        )
    ]

