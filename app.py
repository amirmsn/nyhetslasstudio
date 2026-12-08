# app.py
# ------
# This is the MAIN file of the web app. Streamlit reruns this entire script
# from top to bottom every time the user interacts with the page (clicks a
# button, selects a radio option, etc.), so think of it as "the page recipe"
# rather than a traditional program that runs once.
#
# What this app does, in plain language:
#   1. Shows a sidebar where the user first picks a news SOURCE (8 Sidor or
#      Omni), then a category within that source.
#   2. Downloads ("scrapes") the list of article headlines for that category.
#   3. When the user picks an article, it downloads the full article text.
#   4. It displays the article text using a custom HTML component where every
#      word is clickable.
#   5. When the user clicks a word, it looks up that word's meaning (using
#      NLP + a Swedish-English dictionary) and shows it in a popup window.
#
# Each news source is scraped by its own dedicated module (scraper.py for
# 8 Sidor, omni_scraper.py for Omni, aftonbladet_scraper.py for Aftonbladet),
# but all of them return the exact same shape of data (a dict with "title",
# "paragraphs", "image_url", "url"), so the rest of this file (hero image,
# reader component, word lookup) doesn't need to know or care which source
# an article came from.

import base64  # Used to embed the flag image directly into the page's HTML (no separate network request needed).
import html  # Built-in module used to safely escape text before putting it into HTML (prevents broken/unsafe HTML).
import sys
from pathlib import Path
from urllib.parse import urlencode  # Used to build the shareable article link's query string.
import streamlit as st  # Streamlit is the framework that turns this Python script into a web app.

# This makes sure Python can find our other files (nlp_engine.py, scraper.py, etc.)
# no matter which folder we were in when we started the app.
sys.path.insert(0, str(Path(__file__).resolve().parent))

# Import our own helper modules (other .py files in this project).
import nlp_engine  # Handles looking up word meanings (dictionary + grammar).
import scraper  # Handles downloading article lists and article text from 8 Sidor.
import omni_scraper  # Handles downloading article lists and article text from Omni.
import aftonbladet_scraper  # Handles downloading article lists and article text from Aftonbladet.
from reader_component import article_reader  # Our custom "clickable text" HTML widget.

# A real Swedish flag image file (see assets/generate_sweden_flag.py). We use
# this instead of typing the 🇸🇪 emoji character directly: flag emoji only
# look like flags if the viewer's operating system font supports it, and
# Windows intentionally does NOT draw country flag emoji as flags (it shows
# plain letters like "SE" instead). An actual image renders identically in
# every browser/OS, so this avoids the "flag missing on some browsers" issue.
SWEDEN_FLAG_ICON = Path(__file__).resolve().parent / "assets" / "sweden_flag.png"
# Pre-encode the flag image as base64 text so we can embed it directly inside
# the HTML below (a "data URI"), instead of relying on Streamlit's st.image()
# widget - which applies rounded corners by default and doesn't line up
# vertically with regular text. Embedding our own <img> tag lets us control
# both things precisely.
SWEDEN_FLAG_ICON_B64 = base64.b64encode(SWEDEN_FLAG_ICON.read_bytes()).decode("ascii")

# Configure basic page settings: browser tab title, icon, and a wide layout.
st.set_page_config(page_title="Nyhetslässtudio", page_icon=str(SWEDEN_FLAG_ICON), layout="wide")

# "Session state" is Streamlit's way of remembering values between reruns of
# the script (normally every variable would reset each time the page reruns).
# Here we remember the ID of the last word-click event we already handled, so
# we don't re-open the same popup twice for the same click.
if "last_handled_event" not in st.session_state:
    st.session_state.last_handled_event = None

# --- Deep-linking (shareable article links) ---
# By default a Streamlit app is a single page: which article you're reading
# lives only in memory (widget state), not in the browser's address bar, so
# "sharing the page" always just shares the app's bare root URL, no matter
# which article is open. To make individual articles shareable/bookmarkable,
# we mirror the current selection (source + category + article URL) into the
# browser's query string via `st.query_params`. We read it back here, before
# building the sidebar widgets, so a shared link reopens the exact same
# article; we write it back further down once this rerun's final selection
# is known, keeping the address bar in sync as the user browses.
query_params = st.query_params
qp_source = query_params.get("src")
qp_category = query_params.get("cat")
qp_article_url = query_params.get("url")

# Short, URL-friendly codes for each news source (used in the "src" query
# parameter), mapped both ways.
SOURCE_CODES = {"8 Sidor": "8sidor", "Omni": "omni", "Aftonbladet": "aftonbladet"}
SOURCE_LABELS = {code: label for label, code in SOURCE_CODES.items()}


# @st.cache_data tells Streamlit: "remember the result of this function for a
# while, and if it's called again with the same arguments, reuse the saved
# result instead of running it again." This avoids re-downloading data from
# the internet every single time the page reruns. Each news source gets its
# own pair of cached functions, since they call different scraper modules.
@st.cache_data(ttl=1800, show_spinner="Hämtar nyheter från 8 Sidor...")  # ttl=1800 seconds = cache expires after 30 minutes.
def cached_links_8sidor(category: str):
    """Get the list of article headlines/links for a given 8 Sidor category (cached)."""
    return scraper.fetch_article_links(category=category, limit=12)


@st.cache_data(ttl=3600, show_spinner="Laddar artikel...")  # ttl=3600 seconds = cache expires after 1 hour.
def cached_article_8sidor(url: str):
    """Get the full text/content of one 8 Sidor article (cached so re-reading is instant)."""
    return scraper.fetch_article_content(url)


@st.cache_data(ttl=1800, show_spinner="Hämtar nyheter från Omni...")
def cached_links_omni(category: str):
    """Get the list of article headlines/links for a given Omni category (cached)."""
    return omni_scraper.fetch_article_links(category=category, limit=12)


@st.cache_data(ttl=3600, show_spinner="Laddar artikel...")
def cached_article_omni(url: str):
    """Get the full text/content of one Omni article (cached so re-reading is instant)."""
    return omni_scraper.fetch_article_content(url)


@st.cache_data(ttl=1800, show_spinner="Hämtar nyheter från Aftonbladet...")
def cached_links_aftonbladet(category: str):
    """Get the list of article headlines/links for a given Aftonbladet category (cached)."""
    return aftonbladet_scraper.fetch_article_links(category=category, limit=12)


@st.cache_data(ttl=3600, show_spinner="Laddar artikel...")
def cached_article_aftonbladet(url: str):
    """Get the full text/content of one Aftonbladet article (cached so re-reading is instant)."""
    return aftonbladet_scraper.fetch_article_content(url)


# @st.dialog creates a popup/modal window. This function builds the popup that
# shows up after the user clicks a word in the article, explaining its meaning.
@st.dialog("📖 Ordförklaring")
def show_word_popup(word_info: dict):
    """Display the word, its base form (lemma), word type, dictionary meaning,
    a contextual translation, and an example sentence."""
    st.markdown(f"### {word_info['surface_form']}")
    st.caption(f"Grundform: **{word_info['lemma']}** · Ordklass: *{word_info['pos']}*")

    st.markdown("**📘 Ordboksförklaring (Lexin / Folkets lexikon)**")
    st.info(word_info["meaning"])
    if word_info.get("lexin_url"):
        st.markdown(f"[🔗 Öppna fullständig post i Lexin]({word_info['lexin_url']})")

    st.markdown(f"**Exempelmening:**\n> *“{word_info['sentence']}”*")

    # The dictionary lookup above only ever gives a word's generic base-form
    # meaning. This section instead shows a machine translation of the whole
    # sentence, which captures how the word is actually used *here* (e.g.
    # "dödades" -> "were killed", not just "die"/"kill") - a useful
    # complement when the dictionary entry doesn't quite fit the context.
    context_translation = word_info.get("context_translation") or {}
    if context_translation.get("sentence_en"):
        st.divider()
        st.markdown("**🌐 Kontextöversättning (maskinöversättning av meningen)**")
        st.write(f"🇸🇪 {word_info['sentence']}")
        st.write(f"🇬🇧 {context_translation['sentence_en']}")
        if context_translation.get("word_en"):
            st.caption(
                f"”{word_info['surface_form']}” i just denna mening ≈ "
                f"**{context_translation['word_en']}**"
            )


# --- Sidebar ---
# Everything inside this "with" block is drawn in the left-hand sidebar panel.
with st.sidebar:
    # Show the flag image next to the title instead of the 🇸🇪 emoji
    # character, for the same cross-browser reason explained above. We build
    # this as one flex row (image + heading side-by-side) so the two always
    # line up vertically, and we set the image's border-radius to 0 so it
    # keeps square corners instead of Streamlit's default rounded image style.
    st.markdown(
        f"""
        <div style="display:flex; align-items:center; gap:0.5rem; margin-bottom:0.5rem; white-space:nowrap;">
            <img src="data:image/png;base64,{SWEDEN_FLAG_ICON_B64}"
                 style="width:28px; height:auto; display:block; border-radius:0; flex-shrink:0;" />
            <h1 style="margin:0; padding:0; font-size:1.5rem; font-weight:700; line-height:1.2;">
                Nyhetslässtudio
            </h1>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # Dropdown menu letting the user pick which news SOURCE to read from.
    # Everything below (categories, headlines, "refresh" button) depends on
    # this choice, so we handle each source in its own branch.
    source_options = ["8 Sidor", "Omni", "Aftonbladet"]
    # If the URL names a valid source (e.g. from a shared link), preselect it;
    # otherwise fall back to the first option as before. This only affects
    # the *initial* value - once the user picks something themselves on this
    # device, Streamlit keeps using their choice on later reruns regardless
    # of what this computed default says.
    default_source = SOURCE_LABELS.get(qp_source, source_options[0])
    source = st.selectbox(
        "Nyhetskälla", source_options, index=source_options.index(default_source)
    )

    if source == "8 Sidor":
        # "Start" mirrors 8sidor.se's own front page ("Startsida"), which
        # mixes the latest articles across all categories - unlike the rest,
        # it isn't a single topic, so it's listed first as a general "latest
        # news" overview.
        category_options = ["Start", "Sverige", "Politik", "Världen", "Din vardag", "Sport", "Kultur"]
        # Same deep-linking idea as the source dropdown above.
        default_category = qp_category if qp_category in category_options else category_options[0]
        # Dropdown menu letting the user pick which news category to browse.
        category = st.selectbox(
            "Välj nyhetskategori",
            category_options,
            index=category_options.index(default_category),
        )
        category_value = category  # Used below to build the shareable link.

        # Clicking this button clears the cached headline list, forcing a
        # fresh download next time cached_links_8sidor() is called.
        if st.button("Uppdatera rubriker", use_container_width=True):
            cached_links_8sidor.clear()

        # Fetch (or reuse cached) headlines for the selected category.
        articles = cached_links_8sidor(category)
    elif source == "Omni":
        # Omni's categories have fixed URL slugs (see omni_scraper.CATEGORIES)
        # rather than being derived from the label text, so we look the slug
        # up from the dictionary instead of guessing it.
        omni_labels = list(omni_scraper.CATEGORIES.keys())
        # The URL stores the slug (stable, English, URL-safe); translate it
        # back to its Swedish label to preselect the dropdown.
        default_omni_label = next(
            (label for label, slug in omni_scraper.CATEGORIES.items() if slug == qp_category),
            omni_labels[0],
        )
        category_label = st.selectbox(
            "Välj nyhetskategori", omni_labels, index=omni_labels.index(default_omni_label)
        )
        category_slug = omni_scraper.CATEGORIES[category_label]
        category_value = category_slug

        if st.button("Uppdatera rubriker", use_container_width=True):
            cached_links_omni.clear()

        articles = cached_links_omni(category_slug)
    else:  # source == "Aftonbladet"
        # Like Omni, Aftonbladet's sections have fixed URL slugs (see
        # aftonbladet_scraper.CATEGORIES) rather than being derived from the
        # label text, so we look the slug up from the dictionary instead of
        # guessing it.
        aftonbladet_labels = list(aftonbladet_scraper.CATEGORIES.keys())
        default_aftonbladet_label = next(
            (label for label, slug in aftonbladet_scraper.CATEGORIES.items() if slug == qp_category),
            aftonbladet_labels[0],
        )
        category_label = st.selectbox(
            "Välj nyhetskategori",
            aftonbladet_labels,
            index=aftonbladet_labels.index(default_aftonbladet_label),
        )
        category_slug = aftonbladet_scraper.CATEGORIES[category_label]
        category_value = category_slug

        if st.button("Uppdatera rubriker", use_container_width=True):
            cached_links_aftonbladet.clear()

        articles = cached_links_aftonbladet(category_slug)

    if not articles:
        # st.stop() immediately halts the script here, so nothing below runs
        # (there's no point showing an article reader if there are no articles).
        st.warning("Inga artiklar hittades just nu.")
        st.stop()

    # Build a radio button list of article titles so the user can pick one to read.
    article_titles = [a["title"] for a in articles]
    # If the URL points at one of these articles (a shared link), preselect
    # it; otherwise default to the first (most recent) headline as before.
    default_article_index = 0
    if qp_article_url:
        for i, a in enumerate(articles):
            if a["url"] == qp_article_url:
                default_article_index = i
                break
    selected_title = st.radio("Senaste artiklarna", article_titles, index=default_article_index)
    # Find the full article dict (title + url) matching the title the user picked.
    selected_article = next(a for a in articles if a["title"] == selected_title)

    # Keep the browser's address bar in sync with the current selection, so
    # that copying/bookmarking/reloading it takes you straight back to this
    # exact article instead of always landing on the default one.
    st.query_params["src"] = SOURCE_CODES[source]
    st.query_params["cat"] = category_value
    st.query_params["url"] = selected_article["url"]

# --- Main Reader View ---
# Download (or reuse cached) the full text of the article the user selected,
# using whichever source's cached fetch function matches the sidebar choice.
if source == "8 Sidor":
    article_data = cached_article_8sidor(selected_article["url"])
elif source == "Omni":
    article_data = cached_article_omni(selected_article["url"])
else:  # source == "Aftonbladet"
    article_data = cached_article_aftonbladet(selected_article["url"])
# html.escape() makes the title safe to insert into raw HTML below, preventing
# special characters (like <, >, ") from breaking the page layout.
safe_title = html.escape(article_data["title"])

if article_data.get("image_url"):
    # Some articles have a header image. If so, we build a custom HTML "hero"
    # banner: the image as a background, with a dark gradient overlay and the
    # article title written on top of it.
    safe_img = html.escape(article_data["image_url"], quote=True)
    st.markdown(
        f"""
        <div style="
            position: relative;
            width: 100%;
            max-width: 900px;
            aspect-ratio: 16 / 9;
            border-radius: 12px;
            overflow: hidden;
            margin-bottom: 0.75rem;
            box-shadow: 0 4px 12px rgba(0,0,0,0.25);
            background-image: url('{safe_img}');
            background-size: 118%;
            background-position: center;
            background-repeat: no-repeat;
        ">
            <div style="
                position: absolute;
                inset: 0;
                background: linear-gradient(to top, rgba(15, 23, 42, 0.94) 0%, rgba(15, 23, 42, 0.45) 45%, rgba(15, 23, 42, 0) 100%);
                display: flex;
                align-items: flex-end;
                padding: 1.75rem;
            ">
                <h2 style="color: #ffffff; margin: 0; font-size: 2.2rem; font-weight: 700; line-height: 1.2; text-shadow: 0 2px 8px rgba(0,0,0,0.75);">
                    {safe_title}
                </h2>
            </div>
        </div>
        """,
        unsafe_allow_html=True,  # Required because we're injecting raw HTML/CSS (Streamlit blocks this by default for safety).
    )
else:
    # No image available, so just show a plain text subheading instead.
    st.subheader(article_data["title"])

st.caption(f"Källa: {article_data['url']}")

# A direct, shareable link to this exact article: the same source/category/
# article-url query parameters we just synced to the address bar above,
# rebuilt into a full URL. `st.context.url` gives us the app's own address
# (scheme + domain + port + path, with no query string) as seen by the
# visitor's browser, so this works correctly both locally and once deployed,
# without us needing to hardcode any host.
share_url = f"{st.context.url}?{urlencode({'src': SOURCE_CODES[source], 'cat': category_value, 'url': selected_article['url']})}"
with st.expander("🔗 Dela den här artikeln"):
    st.code(share_url, language=None, wrap_lines=True)
    st.caption("Kopiera länken ovan (kopieringsikonen syns när du hovrar) - den öppnar exakt den här artikeln.")

# Render the article body using our custom component (see
# reader_component/index.html). It displays each paragraph with every word
# wrapped so it can be clicked, and reports back which word was clicked.
selection = article_reader(
    paragraphs=article_data["paragraphs"],
    key=f"reader_{source}_{selected_article['url']}",  # Unique key per article so Streamlit treats each article as a separate component instance.
)

# `selection` is None until the user clicks a word. Once they do, it contains
# the clicked word, its paragraph, and a unique event_id.
if (
    selection
    and selection.get("selected_text")
    # Only react if this is a *new* click we haven't already shown a popup for
    # (otherwise Streamlit reruns would keep reopening the same popup).
    and selection.get("event_id") != st.session_state.last_handled_event
):
    st.session_state.last_handled_event = selection["event_id"]
    # Ask the NLP engine to figure out the word's meaning, base form, and word type.
    word_info = nlp_engine.lookup_selection(
        selection["selected_text"], selection["paragraph"]
    )
    show_word_popup(word_info)