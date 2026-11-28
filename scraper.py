import re
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

BASE_URL = "https://8sidor.se"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:131.0) Gecko/20100101 Firefox/131.0"
}


def fetch_article_links(category: str = "sverige", limit: int = 12) -> list[dict]:
    slug = category.lower().replace(" ", "-").replace("ä", "a").replace("ö", "o").replace("å", "a")
    url = f"{BASE_URL}/kategori/{slug}/"
    resp = requests.get(url, headers=HEADERS, timeout=12)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    articles = []
    seen = set()

    for a in soup.select("article a[href], h2 a[href], h3 a[href]"):
        raw_href = a["href"]
        if "#comment" in raw_href.lower() or "#respond" in raw_href.lower():
            continue

        href = urljoin(BASE_URL, raw_href).split("#")[0]
        title = a.get_text(" ", strip=True)

        if (
            re.search(r"/20\d{2}/\d{2}/", href)
            and href not in seen
            and len(title) > 5
            and "kommentar" not in title.lower()
        ):
            seen.add(href)
            articles.append({"title": title, "url": href})
        if len(articles) >= limit:
            break

    return articles


def fetch_article_content(url: str) -> dict:
    resp = requests.get(url, headers=HEADERS, timeout=12)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    title_el = soup.find("h1")
    title = title_el.get_text(" ", strip=True) if title_el else "Utan rubrik"

    article_body = soup.find("article") or soup.find("main") or soup
    paragraphs = []
    for p in article_body.find_all("p"):
        text = p.get_text(" ", strip=True)
        if len(text) > 20 and not any(
            skip in text.lower()
            for skip in ["kommentarer", "lyssna på texten", "prenumerera", "cookie"]
        ):
            paragraphs.append(text)

    # Locate highest-resolution featured article image
    image_url = None
    for img in article_body.find_all("img"):
        if img.get("srcset"):
            candidates = [s.strip().split(" ")[0] for s in img["srcset"].split(",") if s.strip()]
            if candidates:
                image_url = urljoin(BASE_URL, candidates[-1])
                break
        src = img.get("src") or img.get("data-src")
        if src and not any(skip in src.lower() for skip in ["logo", "icon", "avatar", ".svg"]):
            image_url = urljoin(BASE_URL, src)
            break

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