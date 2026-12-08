# omni_scraper.py
# ----------------
# This file is responsible for getting news content from the Omni
# (omni.se) website - a second Swedish news source, in addition to 8 Sidor
# (see scraper.py). It works the same way as scraper.py: download the raw
# HTML with `requests`, then pick out the pieces we care about with
# `BeautifulSoup`.
#
# Omni's website happens to be built with a JavaScript framework, but - good
# news for us - it still sends fully-formed article HTML on the very first
# request (this is called "server-side rendering"), so we don't need a real
# browser to read it; plain HTML scraping works just like it does for 8sidor.se.
#
# Omni's HTML uses auto-generated CSS class names that can change whenever
# Omni redeploys their site (e.g. "_teaserTitle_omy5o_1"), so instead of
# relying on those, we match on things that are much less likely to change:
# the `data-testid="article-teaser-link"` attribute (added by Omni's own
# developers for their automated tests) and the `aria-label` attribute (added
# for accessibility, and conveniently it's always the exact headline text).

from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

BASE_URL = "https://omni.se"
# Websites sometimes block requests that don't look like they come from a
# real web browser. Sending a realistic "User-Agent" header reduces the
# chance of being blocked.
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:131.0) Gecko/20100101 Firefox/131.0"
}

# Omni's real category pages (found via their public sitemap,
# https://omni.se/sitemap-static.xml). The dictionary keys are the
# human-readable Swedish labels shown in our app's sidebar; the values are
# the URL path Omni uses for that category. An empty string means "the
# front page" (Omni's top headlines, at https://omni.se/ itself).
CATEGORIES: dict[str, str] = {
    "Toppnyheter": "",
    "Senaste nytt": "senaste",
    "Inrikes": "inrikes",
    "Utrikes": "utrikes",
    "Ekonomi": "ekonomi",
    "Politik": "politik",
    "Opinion": "opinion",
    "Sport": "sport",
    "Nöje & Kultur": "noje-kultur",
    "Tech": "tech",
}

# Omni marks subscriber-only ("Omni Mer") articles with this exact label
# instead of a normal preview summary. We can't read the full text of those
# (it's behind a paywall), so we skip them from the headline list entirely
# rather than showing an article that turns out to be unreadable.
_PREMIUM_LABEL = "Omni Mer"


def fetch_article_links(category: str = "", limit: int = 12) -> list[dict]:
    """Download a category page (e.g. 'sport') and extract a list of
    article headlines + links from it. `category` must be one of the slug
    values in CATEGORIES (an empty string means the front page)."""
    url = f"{BASE_URL}/{category}" if category else BASE_URL
    resp = requests.get(url, headers=HEADERS, timeout=12)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    articles = []
    seen = set()  # Keeps track of URLs we've already added, so we don't list the same article twice.

    for a in soup.select('a[data-testid="article-teaser-link"]'):
        # Skip subscriber-only articles - we wouldn't be able to show their
        # full text anyway (see _PREMIUM_LABEL above).
        if _PREMIUM_LABEL in a.get_text(" ", strip=True):
            continue

        href = urljoin(BASE_URL, a["href"]).split("#")[0]
        # The aria-label attribute (added for screen-reader accessibility)
        # conveniently always contains the exact article headline text,
        # which saves us from having to dig through Omni's auto-generated
        # <h2> markup to find it.
        title = (a.get("aria-label") or "").strip()

        if title and href not in seen:
            seen.add(href)
            articles.append({"title": title, "url": href})
        if len(articles) >= limit:
            break

    return articles


def fetch_article_content(url: str) -> dict:
    """Download a single Omni article page and extract its title,
    paragraphs, and a representative image. Returns the same shape of
    dictionary as scraper.fetch_article_content(), so the rest of the app
    can treat articles from either news source identically."""
    resp = requests.get(url, headers=HEADERS, timeout=12)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    title_el = soup.find("h1")
    title = title_el.get_text(" ", strip=True) if title_el else "Utan rubrik"

    # Omni wraps each article's body paragraphs in a <div> whose CSS class
    # starts with "_textContainer_" (the rest of the class name is a
    # randomly generated hash that changes between Omni site deployments, so
    # we only match the stable prefix). If that ever stops existing, fall
    # back to grabbing every paragraph from the whole page.
    text_container = soup.find(
        "div", class_=lambda c: bool(c) and c.startswith("_textContainer_")
    )
    paragraph_source = text_container or soup
    paragraphs = [
        text
        for p in paragraph_source.find_all("p")
        if (text := p.get_text(" ", strip=True)) and len(text) > 20
    ]

    # Locate the article's main photo. Omni, like 8sidor.se, offers several
    # resolutions via "srcset" - we pick the last (highest-resolution) one.
    image_url = None
    main_figure = soup.find("figure")
    if main_figure:
        img = main_figure.find("img")
        if img and img.get("srcset"):
            candidates = [s.strip().split(" ")[0] for s in img["srcset"].split(",") if s.strip()]
            if candidates:
                image_url = urljoin(BASE_URL, candidates[-1])
        elif img and img.get("src"):
            image_url = urljoin(BASE_URL, img["src"])

    if not image_url:
        og_image = soup.find("meta", property="og:image")
        if og_image and og_image.get("content"):
            image_url = urljoin(BASE_URL, og_image["content"])

    return {
        "title": title,
        "paragraphs": paragraphs,
        "image_url": image_url,
        "url": url,
    }
