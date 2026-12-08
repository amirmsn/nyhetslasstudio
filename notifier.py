# notifier.py
# -----------
# Standalone script that monitors the 8 Sidor front page ("Start") and sends
# a single daily digest of newly published articles to a Telegram group.
#
# Designed to be run on a daily schedule (e.g. via GitHub Actions) using a
# lightweight JSON state file to remember which article URLs have already been
# sent, avoiding duplicate notifications across days.
#
# Required environment variables (unless --dry-run is used):
#   TELEGRAM_BOT_TOKEN  - Bot token from @BotFather
#   TELEGRAM_CHAT_ID    - Target group/chat ID (usually negative for groups)
#
# Optional environment variables:
#   NYHETSLAS_APP_URL   - Base URL of your deployed Nyhetslässtudio app; when
#                         set, each digest item also includes a deep link to
#                         open the article directly in the word-lookup reader.
#   STATE_FILE          - Path to the JSON state file (default: .notifier_state.json)

from __future__ import annotations

import argparse
import html
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scraper

STOCKHOLM_TZ = ZoneInfo("Europe/Stockholm")
DEFAULT_STATE_FILE = ".notifier_state.json"
DEFAULT_FETCH_LIMIT = 20
MAX_STORED_URLS = 200
TELEGRAM_SOFT_LIMIT = 3800
TELEGRAM_API_BASE = "https://api.telegram.org"


def load_state(path: Path) -> dict:
    """Load persisted seen-URL state from disk, or return an empty cold-start state."""
    if not path.exists():
        return {"initialized": False, "seen_urls": [], "last_run_at": None}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"initialized": False, "seen_urls": [], "last_run_at": None}

    seen_urls = data.get("seen_urls")
    if not isinstance(seen_urls, list):
        seen_urls = []
    return {
        "initialized": bool(data.get("initialized", bool(seen_urls))),
        "seen_urls": [u for u in seen_urls if isinstance(u, str)],
        "last_run_at": data.get("last_run_at"),
    }


def save_state(path: Path, seen_urls: list[str], now: datetime) -> None:
    """Persist seen URLs (most recent first, deduplicated and bounded)."""
    deduped = list(dict.fromkeys(seen_urls))[:MAX_STORED_URLS]
    payload = {
        "initialized": True,
        "last_run_at": now.astimezone(timezone.utc).isoformat(),
        "seen_urls": deduped,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def build_summary(paragraphs: list[str], max_chars: int = 220) -> str:
    """Create a short, readable preview snippet from an article's body paragraphs."""
    cleaned = [" ".join(p.split()) for p in paragraphs if p and p.strip()]
    if not cleaned:
        return ""

    combined = " ".join(cleaned[:2])
    if len(combined) <= max_chars:
        return combined

    cutoff = combined.rfind(" ", 0, max_chars - 1)
    if cutoff < max_chars // 2:
        cutoff = max_chars - 1
    snippet = combined[:cutoff].rstrip(" ,;:-")
    return f"{snippet}…"


def is_recent_article(
    published_at: datetime | None,
    now: datetime,
    max_age_hours: int = 36,
) -> bool | None:
    """Return True/False if published_at falls within max_age_hours of now, or None if unknown."""
    if published_at is None:
        return None

    local_now = now.astimezone(STOCKHOLM_TZ)
    # Date-only metadata (e.g. YYYY-MM-DD) parses as naive midnight; compare calendar days.
    if (
        published_at.tzinfo is None
        and published_at.hour == 0
        and published_at.minute == 0
        and published_at.second == 0
    ):
        earliest_date = (local_now - timedelta(hours=max_age_hours)).date()
        return published_at.date() >= earliest_date

    aware_pub = (
        published_at.replace(tzinfo=STOCKHOLM_TZ)
        if published_at.tzinfo is None
        else published_at
    )
    return (local_now - aware_pub.astimezone(STOCKHOLM_TZ)) <= timedelta(hours=max_age_hours)


def collect_new_articles(
    links: list[dict],
    state: dict,
    now: datetime,
    fetch_html=None,
    cold_start_max_age_hours: int = 36,
    cold_start_fallback_limit: int = 3,
    cold_start_max_items: int = 8,
) -> tuple[list[dict], list[str]]:
    """Identify unseen articles on 8 Sidor's Start page and fetch their summaries.

    Returns (items_to_notify, updated_seen_urls).
    """
    fetch_html = fetch_html or scraper.fetch_article_html
    seen_list = list(state.get("seen_urls", []))
    seen_set = set(seen_list)
    unseen_links = [item for item in links if item["url"] not in seen_set]

    enriched: list[dict] = []
    for link in unseen_links:
        title = link["title"]
        summary = ""
        published_at = None
        try:
            raw_html = fetch_html(link["url"])
            parsed = scraper.parse_article_content(raw_html, link["url"])
            if parsed.get("title") and parsed["title"] != "Utan rubrik":
                title = parsed["title"]
            summary = build_summary(parsed.get("paragraphs", []))
            published_at = scraper.extract_published_at(raw_html)
        except Exception as exc:
            # Keep the headline + URL even if a single article page fails to fetch.
            print(f"Warning: failed to fetch article details for {link['url']}: {exc}", file=sys.stderr)

        enriched.append(
            {
                "title": title,
                "summary": summary,
                "url": link["url"],
                "published_at": published_at,
            }
        )

    if not state.get("initialized", False):
        dated = [item for item in enriched if item["published_at"] is not None]
        if dated:
            items_to_notify = [
                item
                for item in enriched
                if is_recent_article(item["published_at"], now, cold_start_max_age_hours) is True
            ][:cold_start_max_items]
        else:
            items_to_notify = enriched[:cold_start_fallback_limit]
    else:
        items_to_notify = enriched

    current_urls = [item["url"] for item in links]
    updated_seen = list(dict.fromkeys(current_urls + seen_list))[:MAX_STORED_URLS]
    return items_to_notify, updated_seen


def _format_article_block(index: int, item: dict, app_url: str | None = None) -> str:
    """Format a single article entry using Telegram-safe HTML."""
    safe_title = html.escape(item["title"])
    safe_url = html.escape(item["url"], quote=True)
    lines = [f"{index}. <b>{safe_title}</b>"]

    if item.get("summary"):
        lines.append(html.escape(item["summary"]))

    link_parts = [f'🔗 <a href="{safe_url}">Läs på 8 Sidor</a>']
    if app_url:
        base = app_url.rstrip("/")
        query = urlencode({"src": "8sidor", "cat": "Start", "url": item["url"]})
        safe_app_url = html.escape(f"{base}/?{query}", quote=True)
        link_parts.append(f'<a href="{safe_app_url}">Öppna i Nyhetslässtudio</a>')

    lines.append(" · ".join(link_parts))
    return "\n".join(lines)


def format_digest_messages(
    items: list[dict],
    now: datetime,
    app_url: str | None = None,
    max_len: int = TELEGRAM_SOFT_LIMIT,
) -> list[str]:
    """Format the daily digest into one or more Telegram HTML messages under max_len."""
    if not items:
        return []

    date_str = now.astimezone(STOCKHOLM_TZ).strftime("%Y-%m-%d")
    count = len(items)
    count_label = "1 ny artikel på startsidan" if count == 1 else f"{count} nya artiklar på startsidan"
    first_header = f"📰 <b>8 Sidor – Dagens nyheter ({date_str})</b>\n<i>{count_label}</i>"
    cont_header = f"📰 <b>8 Sidor – Dagens nyheter ({date_str}, forts.)</b>"

    messages: list[str] = []
    current = first_header

    for idx, item in enumerate(items, start=1):
        block = _format_article_block(idx, item, app_url=app_url)
        candidate = f"{current}\n\n{block}"
        if len(candidate) <= max_len:
            current = candidate
        else:
            if current not in (first_header, cont_header):
                messages.append(current)
                current = cont_header
                candidate = f"{current}\n\n{block}"
            if len(candidate) <= max_len:
                current = candidate
            else:
                # Single block still exceeds max_len: drop summary rather than slicing HTML tags.
                compact_item = {**item, "summary": ""}
                compact_block = _format_article_block(idx, compact_item, app_url=app_url)
                compact_candidate = f"{current}\n\n{compact_block}"
                if current not in (first_header, cont_header) and len(compact_candidate) > max_len:
                    messages.append(current)
                    current = cont_header
                    compact_candidate = f"{current}\n\n{compact_block}"
                current = compact_candidate

    if current not in (first_header, cont_header) or not messages:
        messages.append(current)

    return messages


def send_telegram_messages(token: str, chat_id: str, messages: list[str]) -> None:
    """Send one or more HTML-formatted messages to a Telegram chat/group."""
    endpoint = f"{TELEGRAM_API_BASE}/bot{token}/sendMessage"
    for message in messages:
        resp = requests.post(
            endpoint,
            json={
                "chat_id": chat_id,
                "text": message,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=15,
        )
        resp.raise_for_status()
        body = resp.json()
        if not body.get("ok"):
            raise RuntimeError(f"Telegram API error: {body}")


def run_digest(
    state_path: Path,
    token: str | None = None,
    chat_id: str | None = None,
    app_url: str | None = None,
    limit: int = DEFAULT_FETCH_LIMIT,
    dry_run: bool = False,
    notify_empty: bool = False,
    now: datetime | None = None,
) -> int:
    """Run one daily digest check. Returns the number of articles included in the digest."""
    current_time = now or datetime.now(timezone.utc)
    state = load_state(state_path)

    links = scraper.fetch_article_links(category="Start", limit=limit)
    items, updated_seen = collect_new_articles(links, state=state, now=current_time)

    if not items:
        if notify_empty:
            date_str = current_time.astimezone(STOCKHOLM_TZ).strftime("%Y-%m-%d")
            messages = [f"📰 <b>8 Sidor – {date_str}</b>\nInga nya artiklar på startsidan idag."]
        else:
            messages = []
    else:
        messages = format_digest_messages(items, now=current_time, app_url=app_url)

    if dry_run:
        if messages:
            for i, msg in enumerate(messages, start=1):
                print(f"--- DRY RUN MESSAGE {i}/{len(messages)} ---")
                print(msg)
        else:
            print("DRY RUN: No new articles to notify.")
        return len(items)

    if messages:
        if not token or not chat_id:
            raise ValueError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set.")
        send_telegram_messages(token, chat_id, messages)
        print(f"Sent {len(messages)} Telegram digest message(s) covering {len(items)} article(s).")
    else:
        print("No new articles on 8 Sidor Start; skipping Telegram notification.")

    save_state(state_path, updated_seen, now=current_time)
    return len(items)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Send a daily Telegram digest of new 8 Sidor Start articles."
    )
    parser.add_argument(
        "--state-file",
        default=os.environ.get("STATE_FILE", DEFAULT_STATE_FILE),
        help="Path to the JSON file used to track already-sent article URLs.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_FETCH_LIMIT,
        help="Maximum number of front-page links to inspect.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=os.environ.get("DRY_RUN", "").lower() in ("1", "true", "yes"),
        help="Print the digest instead of sending to Telegram or saving state.",
    )
    parser.add_argument(
        "--notify-empty",
        action="store_true",
        help="Send a notice even when there are no new articles.",
    )
    args = parser.parse_args()

    run_digest(
        state_path=Path(args.state_file),
        token=os.environ.get("TELEGRAM_BOT_TOKEN"),
        chat_id=os.environ.get("TELEGRAM_CHAT_ID"),
        app_url=os.environ.get("NYHETSLAS_APP_URL") or None,
        limit=args.limit,
        dry_run=args.dry_run,
        notify_empty=args.notify_empty,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
