# aftonbladet_scraper.py
# -----------------------
# This file is responsible for getting news content from Aftonbladet
# (aftonbladet.se) - a third Swedish news source, in addition to 8 Sidor
# (scraper.py) and Omni (omni_scraper.py). It works the same way as the
# other two: download the raw HTML with `requests`, then pick out the
# pieces we care about with `BeautifulSoup`.
#
# Before adding this source we checked Aftonbladet's robots.txt: it allows
# normal web crawling (Allow: /) except for a handful of specific paths
# (search, archive, embeds) and a long list of AI-training bots - it does
# not forbid scraping in general the way some other Swedish news sites do.
#
# Many Aftonbladet articles require an "Aftonbladet Plus" subscription to
# read in full. The site marks these with a `data-track-access-level`
# attribute ("Free" vs "Paid") on each headline link, so - just like we skip
# "Omni Mer" articles in omni_scraper.py - we skip "Paid" articles entirely
# rather than showing one we can't actually read the full text of.
#
# Only some Aftonbladet sections ("Nyheter", "Senaste nytt", "Kultur",
# "Ledare", "Min ekonomi", "Debatt") use the simple, consistent headline
# list template this scraper understands. Sections like "Sportbladet" and
# "Nöjesbladet" use a much more complex front-page layout (live scores,
# multiple sub-feeds, etc.) that isn't a good fit for this kind of scraping,
# so they're intentionally left out of CATEGORIES below.

from urllib.parse import urljoin, urlparse, parse_qs
import requests
from bs4 import BeautifulSoup

BASE_URL = "https://www.aftonbladet.se"
# Websites sometimes block requests that don't look like they come from a
# real web browser. Sending a realistic "User-Agent" header reduces the
# chance of being blocked.
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:131.0) Gecko/20100101 Firefox/131.0"
}

# The dictionary keys are the human-readable Swedish labels shown in our
# app's sidebar; the values are the URL path Aftonbladet uses for that
# section.
CATEGORIES: dict[str, str] = {
    "Nyheter": "nyheter",
    "Senaste nytt": "senastenytt",
    "Kultur": "kultur",
    "Ledare": "ledare",
    "Min ekonomi": "minekonomi",
    "Debatt": "debatt",
}

# Boilerplate text fragments that sometimes leak into the article body
# alongside the real paragraphs (bylines, timestamps, contact emails, icon
# labels, editorial disclaimers, the "want to write a debate piece?"
# footer shown under every Debatt article) - these aren't part of the
# article itself, so we filter them out.
_BOILERPLATE_SNIPPETS = (
    "@aftonbladet.se",
    "uppdaterad",
    "publicerad",
    "chevron",
    "är en del av aftonbladets",
    "läs mer",
    "dela artikeln",
    "vill du också debattera",
    "skriv runt",
    "skriv max",
    "mejla texten till",
    "skicka med bild",
)


def _is_non_article_link(href: str) -> bool:
    """Teaser links on a section page don't all lead to a normal text
    article. A few point to content types that don't use the standard
    article template at all, so `fetch_article_content()` would come back
    with no title and/or no body text for them:
      - video clips, which live on the separate `tv.aftonbladet.se` site
        and are a video player page, not an article;
      - podcast episodes (`/podcasts/episode/...`), likewise just a player;
      - individual entries of a running live blog ("Liverapport"), linked
        with a `?pinnedEntry=...` query string - the entry's text is
        loaded dynamically and isn't present in the static HTML we fetch.
    We filter these out here (instead of showing a broken "Utan rubrik"
    article with no text) rather than during content fetching, so we don't
    waste a pick on an article the user can't actually read."""
    parsed = urlparse(href)
    if parsed.netloc != "www.aftonbladet.se":
        return True
    if parsed.path.startswith("/podcasts/"):
        return True
    if "pinnedEntry" in parse_qs(parsed.query):
        return True
    return False


def _clean_paragraphs(container) -> list[str]:
    """Pull out the real body text paragraphs from an HTML container,
    filtering out short snippets and known boilerplate."""
    return [
        text
        for p in container.find_all("p")
        if (text := p.get_text(" ", strip=True))
        and len(text) > 20
        and not any(skip in text.lower() for skip in _BOILERPLATE_SNIPPETS)
    ]


def fetch_article_links(category: str = "nyheter", limit: int = 12) -> list[dict]:
    """Download a section page (e.g. 'kultur') and extract a list of
    article headlines + links from it. `category` must be one of the slug
    values in CATEGORIES."""
    url = f"{BASE_URL}/{category}"
    resp = requests.get(url, headers=HEADERS, timeout=12)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    articles = []
    seen = set()  # Keeps track of URLs we've already added, so we don't list the same article twice.

    for a in soup.select('a.teaser[data-track-access-level]'):
        # Skip subscriber-only ("Aftonbladet Plus") articles - we wouldn't
        # be able to show their full text anyway.
        if a.get("data-track-access-level") != "Free":
            continue

        href = urljoin(BASE_URL, a["href"]).split("#")[0]
        if _is_non_article_link(href):
            continue

        # The data-track-name attribute (added by Aftonbladet for their own
        # analytics tracking) conveniently always contains the exact
        # headline text, which saves us from having to dig through
        # Aftonbladet's auto-generated heading markup to find it.
        title = (a.get("data-track-name") or "").strip()

        if title and href not in seen:
            seen.add(href)
            articles.append({"title": title, "url": href})
        if len(articles) >= limit:
            break

    return articles


def fetch_article_content(url: str) -> dict:
    """Download a single Aftonbladet article page and extract its title,
    paragraphs, and a representative image. Returns the same shape of
    dictionary as scraper.fetch_article_content(), so the rest of the app
    can treat articles from any source identically."""
    resp = requests.get(url, headers=HEADERS, timeout=12)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    title_el = soup.find("h1")
    title = title_el.get_text(" ", strip=True) if title_el else "Utan rubrik"

    # Aftonbladet's standard news-article template marks the article text
    # with the schema.org `itemprop="articleBody"` attribute. Some other
    # content (e.g. opinion pieces, list-style articles, reader polls) does
    # use that attribute on the page but leaves it empty (the actual lead
    # paragraph sits outside of it, e.g. next to an interactive widget), so
    # picking the first container that merely *exists* isn't enough - we
    # walk the containers from most to least specific and keep the first
    # one that actually yields real paragraphs, falling back to the
    # <article> tag and finally the whole page.
    paragraphs = []
    for container in (soup.find(attrs={"itemprop": "articleBody"}), soup.find("article"), soup):
        if container is None:
            continue
        paragraphs = _clean_paragraphs(container)
        if paragraphs:
            break

    # Locate the article's main photo. Aftonbladet, like the other two
    # sources, offers several resolutions via "srcset" - we pick the last
    # (highest-resolution) one.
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
