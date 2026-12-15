"""Optional, single-attempt webhook for a pre-approved channel."""
from __future__ import annotations

import os
import re
from datetime import date
from urllib.parse import urlsplit

import requests


class DeliveryBlocked(RuntimeError):
    """Safe, fixed diagnostic; never contains addresses, credentials or responses."""


def _block() -> None:
    raise DeliveryBlocked("Delivery blocked or unconfirmed; do not retry automatically.")


def _issue(issue: dict) -> tuple[str, str, str]:
    if not isinstance(issue, dict):
        _block()
    day = issue.get("date")
    if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        _block()
    try:
        date.fromisoformat(day)
    except ValueError:
        _block()
    link = f"https://smilemaskl.github.io/benefit-hunter/archive/{day}.html"
    count = issue.get("count")
    if (issue.get("link") != link or issue.get("id") != link
            or type(count) is not int or not 1 <= count <= 100000):
        _block()
    return day, link, f"지원금헌터 새 글\n{day} · {count}건\n{link}"


def _secret(name: str) -> str:
    value = os.environ.get(name, "")
    if not value or len(value) > 2048 or any(ord(c) < 33 or ord(c) > 126 for c in value):
        _block()
    return value


def _webhook(route: str) -> str:
    raw = _secret("SLACK_WEBHOOK_URL" if route == "slack" else "DISCORD_WEBHOOK_URL")
    try:
        parsed = urlsplit(raw)
        host = "hooks.slack.com" if route == "slack" else "discord.com"
        pattern = (r"/services/T[A-Za-z0-9]+/B[A-Za-z0-9]+/[A-Za-z0-9]+" if route == "slack"
                   else r"/api/webhooks/[0-9]{10,25}/[A-Za-z0-9_-]{20,200}")
        if (parsed.scheme != "https" or parsed.netloc != host or parsed.hostname != host
                or parsed.query or parsed.fragment or not re.fullmatch(pattern, parsed.path)):
            _block()
    except (ValueError, TypeError):
        _block()
    return raw


def _request(session: requests.Session, method: str, url: str, **kwargs):
    try:
        response = session.request(method, url, timeout=(5, 20), allow_redirects=False, **kwargs)
        if response.status_code not in (200, 201, 202, 204):
            _block()
        return response
    except (requests.RequestException, ValueError, TypeError):
        raise DeliveryBlocked("Delivery blocked or unconfirmed; do not retry automatically.") from None


def _json(response):
    try:
        value = response.json()
        if not isinstance(value, dict):
            _block()
        return value
    except (ValueError, TypeError):
        raise DeliveryBlocked("Delivery blocked or unconfirmed; do not retry automatically.") from None


def deliver(issue: dict, route: str) -> None:
    """Perform one approved route only; failure/ambiguity must consume caller claim.

    Caller must verify free standard runner, approvals, free plan and a durable
    once-per-day claim before calling. Never log request/response objects or use
    retry on this function.
    """
    day, link, text = _issue(issue)
    if route not in ("slack","discord"):
        _block()
    webhook = _webhook(route)
    with requests.Session() as session:
        session.trust_env = False
        session.mount("https://", requests.adapters.HTTPAdapter(max_retries=0))
        if route == "slack":
            response = _request(session, "POST", webhook, json={"text": text, "unfurl_links": False, "unfurl_media": False})
            if response.text.strip() != "ok":
                _block()
        else:
            result = _json(_request(session, "POST", webhook, params={"wait": "true"},
                                    json={"content": text, "allowed_mentions": {"parse": []}}))
            if not isinstance(result.get("id"), str) or not result["id"].isdigit():
                _block()
