# notifier.py
# -----------
# Standalone script that monitors the 8 Sidor front page ("Start") and sends
# a daily digest of newly published articles to a Telegram channel or group,
# sending one photo card per article when an article image is available.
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
TELEGRAM_CAPTION_LIMIT = 1024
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
        image_url = None
        published_at = None
        try:
            raw_html = fetch_html(link["url"])
            parsed = scraper.parse_article_content(raw_html, link["url"])
            if parsed.get("title") and parsed["title"] != "Utan rubrik":
                title = parsed["title"]
            summary = build_summary(parsed.get("paragraphs", []))
            image_url = parsed.get("image_url")
            published_at = scraper.extract_published_at(raw_html)
        except Exception as exc:
            # Keep the headline + URL even if a single article page fails to fetch.
            print(f"Warning: failed to fetch article details for {link['url']}: {exc}", file=sys.stderr)

        enriched.append(
            {
                "title": title,
                "summary": summary,
                "image_url": image_url,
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


def _render_card_html(
    title: str,
    summary: str,
    url: str,
    app_url: str | None = None,
    header_line: str | None = None,
) -> str:
    """Render a single article card in Telegram HTML."""
    lines: list[str] = []
    if header_line:
        lines.append(header_line)
    lines.append(f"<b>{html.escape(title)}</b>")
    if summary:
        lines.append(html.escape(summary))

    if app_url:
        base = app_url.rstrip("/")
        query = urlencode({"src": "8sidor", "cat": "Start", "url": url})
        safe_app_url = html.escape(f"{base}/?{query}", quote=True)
        link_line = f'🔗 <a href="{safe_app_url}">Öppna i Nyhetslässtudio</a>'
    else:
        safe_url = html.escape(url, quote=True)
        link_line = f'🔗 <a href="{safe_url}">Läs på 8 Sidor</a>'
    lines.append(f"\n{link_line}" if summary else link_line)
    return "\n".join(lines)


def format_article_card(
    item: dict,
    app_url: str | None = None,
    header_line: str | None = None,
    max_len: int = TELEGRAM_CAPTION_LIMIT,
) -> str:
    """Format one article card, trimming summary if needed to stay within max_len."""
    title = item["title"]
    summary = item.get("summary") or ""
    url = item["url"]

    rendered = _render_card_html(
        title=title, summary=summary, url=url, app_url=app_url, header_line=header_line
    )
    if len(rendered) <= max_len or not summary:
        return rendered

    # Binary/iterative shrink based on overflow so HTML tags stay intact.
    overflow = len(rendered) - max_len
    target_chars = max(0, len(summary) - overflow - 8)
    while target_chars >= 40:
        trimmed = build_summary([summary], max_chars=target_chars)
        candidate = _render_card_html(
            title=title, summary=trimmed, url=url, app_url=app_url, header_line=header_line
        )
        if len(candidate) <= max_len:
            return candidate
        target_chars -= 25

    return _render_card_html(
        title=title, summary="", url=url, app_url=app_url, header_line=header_line
    )


def build_digest_payloads(
    items: list[dict],
    now: datetime,
    app_url: str | None = None,
    caption_limit: int = TELEGRAM_CAPTION_LIMIT,
    text_limit: int = TELEGRAM_SOFT_LIMIT,
) -> list[dict]:
    """Build per-article photo/text payloads for Telegram."""
    if not items:
        return []

    date_str = now.astimezone(STOCKHOLM_TZ).strftime("%Y-%m-%d")
    payloads: list[dict] = []

    if len(items) == 1:
        item = items[0]
        has_image = bool(item.get("image_url"))
        limit = caption_limit if has_image else text_limit
        card_text = format_article_card(
            item,
            app_url=app_url,
            header_line=f"📰 <b>Nyhetslässtudio – Dagens nyheter ({date_str})</b>\n",
            max_len=limit,
        )
        if has_image:
            payloads.append(
                {"type": "photo", "image_url": item["image_url"], "text": card_text}
            )
        else:
            payloads.append({"type": "text", "text": card_text})
        return payloads

    payloads.append(
        {
            "type": "text",
            "text": (
                f"📰 <b>Nyhetslässtudio – Dagens nyheter ({date_str})</b>\n"
                f"<i>{len(items)} nya artiklar på startsidan</i>"
            ),
        }
    )
    for item in items:
        has_image = bool(item.get("image_url"))
        limit = caption_limit if has_image else text_limit
        card_text = format_article_card(item, app_url=app_url, max_len=limit)
        if has_image:
            payloads.append(
                {"type": "photo", "image_url": item["image_url"], "text": card_text}
            )
        else:
            payloads.append({"type": "text", "text": card_text})

    return payloads


def _post_telegram_text(
    token: str,
    chat_id: str,
    text: str,
    disable_notification: bool = False,
) -> None:
    """Send an HTML text message via Telegram's sendMessage endpoint."""
    resp = requests.post(
        f"{TELEGRAM_API_BASE}/bot{token}/sendMessage",
        json={
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "disable_notification": disable_notification,
        },
        timeout=15,
    )
    resp.raise_for_status()
    body = resp.json()
    if not body.get("ok"):
        raise RuntimeError(f"Telegram API error: {body}")


def _post_telegram_photo(
    token: str,
    chat_id: str,
    image_url: str,
    caption: str,
    disable_notification: bool = False,
) -> None:
    """Send an image + caption via sendPhoto, uploading bytes or falling back to text if needed."""
    endpoint = f"{TELEGRAM_API_BASE}/bot{token}/sendPhoto"
    try:
        resp = requests.post(
            endpoint,
            json={
                "chat_id": chat_id,
                "photo": image_url,
                "caption": caption,
                "parse_mode": "HTML",
                "disable_notification": disable_notification,
            },
            timeout=15,
        )
        resp.raise_for_status()
        body = resp.json()
        if not body.get("ok"):
            raise RuntimeError(f"Telegram API error: {body}")
        return
    except Exception as url_exc:
        # Some hosts block Telegram's image fetcher; try downloading and uploading directly.
        try:
            img_resp = requests.get(image_url, headers=scraper.HEADERS, timeout=15)
            img_resp.raise_for_status()
            filename = Path(image_url.split("?")[0]).name or "article.jpg"
            upload_resp = requests.post(
                endpoint,
                data={
                    "chat_id": chat_id,
                    "caption": caption,
                    "parse_mode": "HTML",
                    "disable_notification": "true" if disable_notification else "false",
                },
                files={"photo": (filename, img_resp.content)},
                timeout=20,
            )
            upload_resp.raise_for_status()
            body = upload_resp.json()
            if not body.get("ok"):
                raise RuntimeError(f"Telegram API error: {body}")
            return
        except Exception as upload_exc:
            print(
                f"Warning: photo send failed for {image_url} ({url_exc}; upload: {upload_exc}); "
                "falling back to text message.",
                file=sys.stderr,
            )
            _post_telegram_text(
                token, chat_id, caption, disable_notification=disable_notification
            )


def send_telegram_payloads(token: str, chat_id: str, payloads: list[dict]) -> None:
    """Send payloads to a Telegram chat/channel, notifying only on the first message."""
    for idx, payload in enumerate(payloads):
        silent = idx > 0
        if payload["type"] == "photo":
            _post_telegram_photo(
                token,
                chat_id,
                payload["image_url"],
                payload["text"],
                disable_notification=silent,
            )
        else:
            _post_telegram_text(
                token,
                chat_id,
                payload["text"],
                disable_notification=silent,
            )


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
            payloads = [
                {
                    "type": "text",
                    "text": f"📰 <b>Nyhetslässtudio – {date_str}</b>\nInga nya artiklar på startsidan idag.",
                }
            ]
        else:
            payloads = []
    else:
        payloads = build_digest_payloads(items, now=current_time, app_url=app_url)

    if dry_run:
        if payloads:
            for i, payload in enumerate(payloads, start=1):
                print(f"--- DRY RUN MESSAGE {i}/{len(payloads)} ({payload['type']}) ---")
                if payload["type"] == "photo":
                    print(f"[PHOTO: {payload['image_url']}]")
                print(payload["text"])
        else:
            print("DRY RUN: No new articles to notify.")
        return len(items)

    if payloads:
        if not token or not chat_id:
            raise ValueError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set.")
        send_telegram_payloads(token, chat_id, payloads)
        print(f"Sent {len(payloads)} Telegram message(s) covering {len(items)} article(s).")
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
