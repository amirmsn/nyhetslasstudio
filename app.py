import html
import sys
from pathlib import Path
import streamlit as st

# Ensure sibling modules resolve cleanly regardless of launch directory
sys.path.insert(0, str(Path(__file__).resolve().parent))

import nlp_engine
import scraper
from reader_component import article_reader

st.set_page_config(page_title="8 Sidor Lässtudio", page_icon="🇸🇪", layout="wide")

if "last_handled_event" not in st.session_state:
    st.session_state.last_handled_event = None


@st.cache_data(ttl=1800, show_spinner="Hämtar nyheter från 8 Sidor...")
def cached_links(category: str):
    return scraper.fetch_article_links(category=category, limit=12)


@st.cache_data(ttl=3600, show_spinner="Laddar artikel...")
def cached_article(url: str):
    return scraper.fetch_article_content(url)


@st.dialog("📖 Ordförklaring (Lexin)")
def show_word_popup(word_info: dict):
    st.markdown(f"### {word_info['surface_form']}")
    st.caption(f"Grundform: **{word_info['lemma']}** · Ordklass: *{word_info['pos']}*")

    st.info(word_info["meaning"])
    if word_info.get("lexin_url"):
        st.markdown(f"[🔗 Öppna fullständig post i Lexin]({word_info['lexin_url']})")

    st.markdown(f"**Exempelmening:**\n> *“{word_info['sentence']}”*")


# --- Sidebar ---
with st.sidebar:
    st.title("🇸🇪 8 Sidor Lässtudio")
    category = st.selectbox(
        "Välj nyhetskategori",
        ["Sverige", "Politik", "Världen", "Din vardag", "Sport", "Kultur"],
    )

    if st.button("Uppdatera rubriker", use_container_width=True):
        cached_links.clear()

    articles = cached_links(category)
    if not articles:
        st.warning("Inga artiklar hittades just nu.")
        st.stop()

    article_titles = [a["title"] for a in articles]
    selected_title = st.radio("Senaste artiklarna", article_titles)
    selected_article = next(a for a in articles if a["title"] == selected_title)

# --- Main Reader View ---
article_data = cached_article(selected_article["url"])
safe_title = html.escape(article_data["title"])

if article_data.get("image_url"):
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
        unsafe_allow_html=True,
    )
else:
    st.subheader(article_data["title"])

st.caption(f"Källa: {article_data['url']}")

selection = article_reader(
    paragraphs=article_data["paragraphs"],
    key=f"reader_{selected_article['url']}",
)

if (
    selection
    and selection.get("selected_text")
    and selection.get("event_id") != st.session_state.last_handled_event
):
    st.session_state.last_handled_event = selection["event_id"]
    word_info = nlp_engine.lookup_selection(
        selection["selected_text"], selection["paragraph"]
    )
    show_word_popup(word_info)