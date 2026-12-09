# scraper.py
# ----------
# This file is responsible for getting news content from the 8sidor.se
# website. "Web scraping" means downloading a web page's HTML and then
# picking out the pieces of information we care about (titles, links,
# paragraphs, images) - the website doesn't provide this data as a tidy API,
# so we have to read its HTML structure ourselves.

import json
import re
import time
from datetime import datetime
from urllib.parse import urljoin  # Combines a base URL with a relative link to build a full, absolute URL.
import requests  # Used to download web pages over HTTP.
from bs4 import BeautifulSoup  # Used to parse HTML and search through it easily.

BASE_URL = "https://8sidor.se"
# Websites sometimes block requests that don't look like they come from a
# real web browser. Sending a realistic "User-Agent" header reduces the
# chance of being blocked.
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:131.0) Gecko/20100101 Firefox/131.0"
}


def _get_with_retries(
    url: str,
    timeout: int = 25,
    attempts: int = 3,
    backoff_seconds: float = 2.0,
) -> requests.Response:
    """GET a URL with polite retries on transient timeouts, network errors, or 5xx/429."""
    for attempt in range(1, attempts + 1):
        try:
            resp = requests.get(url, headers=HEADERS, timeout=timeout)
        except (requests.Timeout, requests.ConnectionError):
            if attempt >= attempts:
                raise
            time.sleep(backoff_seconds * attempt)
            continue

        if resp.status_code in (429, 500, 502, 503, 504) and attempt < attempts:
            time.sleep(backoff_seconds * attempt)
            continue
        resp.raise_for_status()
        return resp
    raise RuntimeError(f"Failed to fetch {url}")


def fetch_article_links(category: str = "sverige", limit: int = 12) -> list[dict]:
    """Download a category page (e.g. 'Sverige') and extract a list of
    article headlines + links from it. Pass category="Start" to instead
    fetch the site's front page ("Startsida") - unlike the other categories,
    8sidor.se has no "/kategori/start/" listing page for this; the front
    page mixes the latest articles across *all* categories and lives at the
    site root, so we request that URL directly instead of building a
    "/kategori/<slug>/" URL."""
    if category.strip().lower() in ("start", "startsida"):
        url = f"{BASE_URL}/"
    else:
        # Turn the category name into a URL-friendly "slug", e.g. "Din vardag" -> "din-vardag".
        slug = category.lower().replace(" ", "-").replace("ä", "a").replace("ö", "o").replace("å", "a")
        url = f"{BASE_URL}/kategori/{slug}/"
    resp = _get_with_retries(url)
    soup = BeautifulSoup(resp.text, "html.parser")

    articles = []
    seen = set()  # Keeps track of URLs we've already added, so we don't list the same article twice.

    # Look for links that are likely to be article headlines: links inside
    # <article> tags, or inside <h2>/<h3> heading tags.
    for a in soup.select("article a[href], h2 a[href], h3 a[href]"):
        raw_href = a["href"]
        # Skip links that just jump to the comments section of an article.
        if "#comment" in raw_href.lower() or "#respond" in raw_href.lower():
            continue

        # Convert a possibly-relative link (e.g. "/2024/05/some-article/")
        # into a full URL, and drop any "#fragment" part at the end.
        href = urljoin(BASE_URL, raw_href).split("#")[0]
        title = a.get_text(" ", strip=True)

        # Only keep this link if it looks like a genuine dated article page
        # (8sidor.se article URLs contain a year/month, e.g. "/2024/05/"),
        # we haven't already added it, the title isn't suspiciously short,
        # and it's not just a "comments" link.
        if (
            re.search(r"/20\d{2}/\d{2}/", href)
            and href not in seen
            and len(title) > 5
            and "kommentar" not in title.lower()
        ):
            seen.add(href)
            articles.append({"title": title, "url": href})
        if len(articles) >= limit:
            break  # Stop once we've collected enough articles.

    return articles


def _parse_datetime(raw: str | None) -> datetime | None:
    """Best-effort parser for ISO-like timestamps found in article metadata."""
    if not raw:
        return None
    cleaned = raw.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(cleaned)
    except ValueError:
        # Try just the YYYY-MM-DD prefix if trailing format is non-standard.
        match = re.match(r"(\d{4}-\d{2}-\d{2})", cleaned)
        if match:
            try:
                return datetime.fromisoformat(match.group(1))
            except ValueError:
                return None
    return None


def _iter_json_ld_dates(soup: BeautifulSoup):
    """Yield datePublished strings from any JSON-LD blocks on the page."""
    for script in soup.find_all("script", type="application/ld+json"):
        raw_json = script.string or script.get_text()
        if not raw_json:
            continue
        try:
            payload = json.loads(raw_json)
        except json.JSONDecodeError:
            continue
        stack = [payload]
        while stack:
            item = stack.pop()
            if isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, dict):
                if isinstance(item.get("datePublished"), str):
                    yield item["datePublished"]
                for val in item.values():
                    if isinstance(val, (dict, list)):
                        stack.append(val)


def extract_published_at(html_text: str) -> datetime | None:
    """Extract an article's publication timestamp from common HTML metadata."""
    soup = BeautifulSoup(html_text, "html.parser")

    for prop in ("article:published_time", "og:published_time"):
        meta = soup.find("meta", property=prop)
        parsed = _parse_datetime(meta.get("content") if meta else None)
        if parsed:
            return parsed

    for name in ("pubdate", "publishdate", "date"):
        meta = soup.find("meta", attrs={"name": name})
        parsed = _parse_datetime(meta.get("content") if meta else None)
        if parsed:
            return parsed

    container = soup.find("article") or soup.find("main") or soup
    for time_el in container.find_all("time"):
        parsed = _parse_datetime(time_el.get("datetime"))
        if parsed:
            return parsed

    for raw_date in _iter_json_ld_dates(soup):
        parsed = _parse_datetime(raw_date)
        if parsed:
            return parsed

    return None


def parse_article_content(html_text: str, url: str) -> dict:
    """Parse a downloaded 8 Sidor article page into title, paragraphs, and image."""
    soup = BeautifulSoup(html_text, "html.parser")

    # The article's main heading is normally the only <h1> on the page.
    title_el = soup.find("h1")
    title = title_el.get_text(" ", strip=True) if title_el else "Utan rubrik"

    # Prefer looking inside the <article> or <main> tag if present (more
    # precise), otherwise fall back to searching the whole page.
    article_body = soup.find("article") or soup.find("main") or soup
    paragraphs = []
    for p in article_body.find_all("p"):
        text = p.get_text(" ", strip=True)
        # Filter out short snippets and known boilerplate text (comment
        # counts, "listen to this text" links, newsletter prompts, cookie
        # notices) that aren't actually part of the article body.
        if len(text) > 20 and not any(
            skip in text.lower()
            for skip in ["kommentarer", "lyssna på texten", "prenumerera", "cookie"]
        ):
            paragraphs.append(text)

    # Locate highest-resolution featured article image
    image_url = None
    for img in article_body.find_all("img"):
        if img.get("srcset"):
            # "srcset" lists multiple image sizes for responsive loading; we
            # assume the last one listed is the largest/highest quality.
            candidates = [s.strip().split(" ")[0] for s in img["srcset"].split(",") if s.strip()]
            if candidates:
                image_url = urljoin(BASE_URL, candidates[-1])
                break
        src = img.get("src") or img.get("data-src")
        # Skip tiny decorative images like logos, icons, and avatars - we
        # only want a real photo to use as the article's hero image.
        if src and not any(skip in src.lower() for skip in ["logo", "icon", "avatar", ".svg"]):
            image_url = urljoin(BASE_URL, src)
            break

    if not image_url:
        # No usable <img> tag found in the body - try the page's Open Graph
        # image meta tag instead (commonly used for social-media link previews).
        og_image = soup.find("meta", property="og:image")
        if og_image and og_image.get("content"):
            image_url = urljoin(BASE_URL, og_image["content"])

    return {
        "title": title,
        "paragraphs": paragraphs,
        "image_url": image_url,
        "url": url,
    }


def fetch_article_html(url: str) -> str:
    """Download the raw HTML of a single 8 Sidor article page."""
    return _get_with_retries(url).text


def fetch_article_content(url: str) -> dict:
    """Download a single article page and extract its title, paragraphs, and
    a representative image."""
    return parse_article_content(fetch_article_html(url), url)
