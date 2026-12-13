"""Shared collector utilities: polite HTTP headers, rate limiting, and raw snapshots."""

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

import requests

DEFAULT_USER_AGENT = (
    "CompetitorTrackerBot/1.0 (+https://github.com/RohithGP05/competitor-tracker)"
)


def get_headers(settings: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    """Build polite request headers from global YAML settings."""
    ua = (settings or {}).get("user_agent") or DEFAULT_USER_AGENT
    return {
        "User-Agent": ua,
        "Accept-Language": "en-IN,en;q=0.9",
    }


def polite_delay(settings: Optional[Dict[str, Any]] = None) -> None:
    """Sleep politely between network requests."""
    delay = float((settings or {}).get("request_delay_seconds", 1.5))
    if delay > 0:
        time.sleep(delay)


def save_raw_snapshot(
    company_slug: str,
    signal_type: str,
    content: Any,
    ext: str = "html",
    settings: Optional[Dict[str, Any]] = None,
) -> str:
    """Persist raw HTML or JSON snapshot to disk for debugging."""
    base_dir = Path((settings or {}).get("raw_snapshot_dir", "data/raw"))
    base_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = base_dir / f"{company_slug}_{signal_type}_{stamp}.{ext}"

    if isinstance(content, (dict, list)):
        path.write_text(json.dumps(content, indent=2, default=str), encoding="utf-8")
    else:
        path.write_text(str(content), encoding="utf-8")

    return str(path)


def fetch_url(
    url: str,
    settings: Optional[Dict[str, Any]] = None,
    params: Optional[Dict[str, Any]] = None,
    timeout: int = 20,
) -> requests.Response:
    """Perform a polite HTTP GET with configured User-Agent and timeout."""
    resp = requests.get(
        url,
        headers=get_headers(settings),
        params=params,
        timeout=timeout,
    )
    resp.raise_for_status()
    polite_delay(settings)
    return resp

