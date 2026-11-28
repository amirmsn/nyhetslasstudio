import html
import re
import sys
from pathlib import Path
import streamlit as st

# Ensure sibling modules resolve cleanly regardless of launch directory
sys.path.insert(0, str(Path(__file__).resolve().parent))

import db
import exporter
import nlp_engine
import scraper
from reader_component import article_reader

st.set_page_config(page_title="8 Sidor Lässtudio", page_icon="🇸🇪", layout="wide")
db.init_db()

if "last_handled_event" not in st.session_state:
    st.session_state.last_handled_event = None


@st.cache_data(ttl=1800, show_spinner="Hämtar nyheter från 8 Sidor...")
def cached_links(category: str):
    return scraper.fetch_article_links(category=category, limit=12)


@st.cache_data(ttl=3600, show_spinner="Laddar artikel...")
def cached_article(url: str):
    return scraper.fetch_article_content(url)


@st.dialog("📖 Ordförklaring (Lexin)")
def show_word_popup(word_info: dict, article_url: str):
    st.markdown(f"### {word_info['surface_form']}")
    st.caption(f"Grundform: **{word_info['lemma']}** · Ordklass: *{word_info['pos']}*")

    st.info(word_info["meaning"])
    if word_info.get("lexin_url"):
        st.markdown(f"[🔗 Öppna fullständig post i Lexin]({word_info['lexin_url']})")

    st.markdown(f"**Exempelmening:**\n> *“{word_info['sentence']}”*")

    st.divider()
    col_add, col_skip = st.columns(2)
    with col_add:
        if st.button("📌 Lägg till för övning", type="primary", use_container_width=True):
            db.upsert_word(
                lemma=word_info["lemma"],
                pos=word_info["pos"],
                status="learning",
                surface_form=word_info["surface_form"],
                meaning=word_info["meaning"],
                sentence=word_info["sentence"],
                url=article_url,
            )
            st.toast(f"Lade till '{word_info['lemma']}' i övningslistan!")
            st.rerun()
    with col_skip:
        if st.button("Hoppa över", use_container_width=True):
            st.rerun()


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

    st.divider()
    stats = db.get_stats()
    col1, col2 = st.columns(2)
    col1.metric("Att öva", stats["learning"])
    col2.metric("Kända ord", stats["known"])

# --- Main Tabs ---
tab_read, tab_practice, tab_export = st.tabs(
    ["📖 Läs & Lyssna", "🧠 Ordförråd & Övning", "📤 Exportera"]
)

# TAB 1: Interactive Read
with tab_read:
    article_data = cached_article(selected_article["url"])
    learning_words = db.get_learning_words()
    saved_surface_forms = [
        w["surface_form"] or w["lemma"] for w in learning_words
    ]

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
        saved_words=saved_surface_forms,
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
        show_word_popup(word_info, article_data["url"])

# TAB 2: Active Recall Practice
with tab_practice:
    learning_words = db.get_learning_words()
    st.subheader(f"Sparade glosor att öva ({len(learning_words)} st)")

    if not learning_words:
        st.info("Inga sparade glosor ännu. Markera ett ord i artikeln för att lägga till det.")
    else:
        for w in learning_words:
            with st.container(border=True):
                surface = w["surface_form"] or w["lemma"]
                masked_sentence = re.sub(
                    re.escape(surface),
                    "________",
                    w["context_sentence"],
                    flags=re.IGNORECASE,
                )
                st.markdown(f"**Ledtråd ({w['pos']}):** {masked_sentence}")

                col_a, col_b, col_c = st.columns([3, 1.5, 1.5])
                with col_a:
                    with st.expander("Visa svar & förklaring"):
                        st.markdown(
                            f"**Ord:** {surface} *(grundform: {w['lemma']})*  \n"
                            f"**Förklaring (Lexin):** {w.get('meaning') or '-'}"
                        )
                with col_b:
                    if st.button("Markera som känd", key=f"master_{w['lemma']}", use_container_width=True):
                        db.upsert_word(lemma=w["lemma"], pos=w["pos"], status="known")
                        st.rerun()
                with col_c:
                    if st.button("Ta bort", key=f"del_{w['lemma']}", use_container_width=True):
                        db.delete_word(w["lemma"])
                        st.rerun()

# TAB 3: Export to Obsidian or CSV
with tab_export:
    st.subheader("Exportera gloslista")
    learning_words = db.get_learning_words()

    default_vault_path = str(
        Path.home() / "GitHub Repositories" / "obsidian_vault" / "Svenska" / "8Sidor"
    )
    vault_dir = st.text_input("Sökväg till Obsidian-mapp", value=default_vault_path)

    col_obs, col_csv = st.columns(2)
    with col_obs:
        if st.button("📝 Skapa Markdown-fil i Obsidian", disabled=not learning_words, use_container_width=True):
            saved_path = exporter.export_to_obsidian(learning_words, vault_dir)
            st.success(f"Sparade gloslista till: `{saved_path}`")

    with col_csv:
        if learning_words:
            csv_data = exporter.export_to_csv_bytes(learning_words)
            st.download_button(
                "⬇️ Ladda ner CSV (för Vocabou)",
                data=csv_data,
                file_name="8sidor-glosor.csv",
                mime="text/csv",
                use_container_width=True,
            )