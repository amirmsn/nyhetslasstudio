import re
import subprocess
import sys
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote
import spacy
import streamlit as st

POS_LABELS_SV = {
    "NOUN": "Substantiv",
    "VERB": "Verb",
    "ADJ": "Adjektiv",
    "ADV": "Adverb",
    "ADP": "Preposition",
    "PRON": "Pronomen",
    "CONJ": "Konjunktion",
    "SCONJ": "Subjunktion",
}

XML_PATH = Path(__file__).parent / "folkets_sv_en.xml"


@st.cache_resource
def load_nlp():
    try:
        return spacy.load("sv_core_news_md")
    except OSError:
        try:
            subprocess.run(
                [sys.executable, "-m", "spacy", "download", "sv_core_news_md"],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return spacy.load("sv_core_news_md")
        except Exception:
            # Lightweight fallback if binary model wheel isn't available on host Python version
            nlp = spacy.blank("sv")
            if "sentencizer" not in nlp.pipe_names:
                nlp.add_pipe("sentencizer")
            return nlp


@st.cache_resource
def load_lexicon_index() -> dict[str, list[str]]:
    """Parses KTH Folkets/Lexin XML into an instant O(1) dictionary lookup index."""
    if not XML_PATH.exists():
        try:
            urllib.request.urlretrieve(
                "https://folkets-lexikon.csc.kth.se/folkets/folkets_sv_en_public.xml",
                XML_PATH,
            )
        except Exception:
            return {}

    index: dict[str, list[str]] = {}
    tree = ET.parse(XML_PATH)
    root = tree.getroot()

    for word_el in root.findall("word"):
        headword = (word_el.get("value") or "").strip().lower()
        if not headword:
            continue

        comment = (word_el.get("comment") or "").strip()
        translations = [
            t.get("value").strip()
            for t in word_el.findall("translation")
            if t.get("value")
        ]
        definitions = [
            d.get("value").strip()
            for d in word_el.findall("definition")
            if d.get("value")
        ]
        examples = [
            ex.get("value").strip()
            for ex in word_el.findall("example")
            if ex.get("value")
        ]

        parts = []
        if definitions:
            parts.append(f"Förklaring: {', '.join(definitions)}")
        if translations:
            parts.append(f"Betydelse: {', '.join(translations)}")
        if comment:
            parts.append(f"({comment})")
        if examples:
            parts.append(f"Ex: ”{examples[0]}”")

        if parts:
            entry_text = "\n\n".join(parts)
            index.setdefault(headword, []).append(entry_text)

    return index


def _guess_swedish_lemma(word: str, index: dict[str, list[str]]) -> str:
    """Dictionary-backed Swedish inflection fallback when full spaCy model isn't loaded."""
    w = word.lower()
    if w in index:
        return w

    # Common Swedish verb, noun, and adjective endings
    suffix_rules = [
        ("ade", "a"),
        ("ar", "a"),
        ("er", ""),
        ("er", "a"),
        ("or", "a"),
        ("rna", ""),
        ("na", ""),
        ("en", ""),
        ("et", ""),
        ("n", ""),
        ("t", ""),
        ("s", ""),
    ]
    for suffix, replacement in suffix_rules:
        if w.endswith(suffix) and len(w) > len(suffix) + 2:
            candidate = w[: -len(suffix)] + replacement
            if candidate in index:
                return candidate
    return w


def lookup_lexin(surface_form: str, lemma: str) -> tuple[str, str]:
    direct_url = f"http://lexin2.nada.kth.se/lexin/#searchinfo=to,swe_swe,{quote(lemma)};"
    index = load_lexicon_index()

    if not index:
        return (
            "Ordboksfilen kunde inte hämtas – öppna länken nedan i Lexin.",
            direct_url,
        )

    guessed = _guess_swedish_lemma(surface_form, index)
    for candidate in dict.fromkeys([lemma.lower(), surface_form.lower(), guessed]):
        if candidate in index:
            return index[candidate][0], direct_url

    return (
        f"Ingen exakt träff för '{lemma}' i den lokala ordlistan – öppna i Lexin nedan.",
        direct_url,
    )


def lookup_selection(selected_text: str, paragraph: str) -> dict:
    nlp = load_nlp()
    clean_sel = selected_text.strip(" .,!?;:\"”’()[]–—-")
    doc = nlp(clean_sel)

    if len(doc) == 1:
        token = doc[0]
        raw_lemma = token.lemma_.lower() if token.lemma_ else clean_sel.lower()
        lemma = raw_lemma or clean_sel.lower()
        pos = POS_LABELS_SV.get(token.pos_, token.pos_ or "Ord")
    else:
        lemma = clean_sel.lower()
        pos = "Uttryck / Fras"

    para_doc = nlp(paragraph)
    matching_sentence = paragraph
    for sent in para_doc.sents:
        if clean_sel.lower() in sent.text.lower():
            matching_sentence = sent.text.strip()
            break

    explanation, lexin_url = lookup_lexin(clean_sel.lower(), lemma)

    return {
        "surface_form": clean_sel,
        "lemma": lemma,
        "pos": pos,
        "meaning": explanation,
        "lexin_url": lexin_url,
        "sentence": matching_sentence,
    }