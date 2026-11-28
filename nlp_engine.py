import re
import subprocess
import sys
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote
import requests
import spacy
import streamlit as st
from bs4 import BeautifulSoup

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


def _candidate_lemmas(word: str) -> list[str]:
    """Generates candidate Swedish base forms (nouns, verbs, adjectives) in priority order."""
    w = word.lower()
    candidates = [w]

    suffix_rules = [
        # Definite plurals
        ("arna", ""),
        ("erna", ""),
        ("orna", "a"),
        ("ena", ""),
        ("en", ""),
        ("et", ""),
        # Indefinite plurals (e.g., flyktingar -> flykting, flickor -> flicka, länder -> land)
        ("ar", ""),
        ("er", ""),
        ("or", "a"),
        ("r", ""),
        # Verbs (present, past, supine, passive)
        ("ade", "a"),
        ("ades", "a"),
        ("ar", "a"),
        ("er", "a"),
        ("dde", ""),
        ("tt", ""),
        ("de", "a"),
        ("te", "a"),
        ("at", "a"),
        ("it", "a"),
        ("s", ""),
        # Adjectives / simple definite
        ("are", ""),
        ("ast", ""),
        ("aste", ""),
        ("a", ""),
        ("e", ""),
        ("t", ""),
        ("n", ""),
    ]

    for suffix, replacement in suffix_rules:
        if w.endswith(suffix) and len(w) > len(suffix) + 1:
            cand = w[: -len(suffix)] + replacement
            if cand not in candidates:
                candidates.append(cand)

    return candidates


@st.cache_data(ttl=86400, show_spinner=False)
def _lookup_sv_wiktionary(term: str) -> str:
    """Fallback lookup from Swedish Wiktionary when a word is absent from Folkets XML."""
    headers = {"User-Agent": "8SidorLasstudio/1.0 (https://github.com/amirmsn/8sidor_lasstudio)"}
    url = f"https://sv.wiktionary.org/api/rest_v1/page/definition/{quote(term.lower())}"
    try:
        resp = requests.get(url, headers=headers, timeout=5)
        if resp.status_code != 200:
            return ""
        data = resp.json()
        defs = []
        for entry in data.get("sv", []):
            for d in entry.get("definitions", []):
                clean_def = BeautifulSoup(d.get("definition", ""), "html.parser").get_text(" ", strip=True)
                if clean_def:
                    defs.append(clean_def)
                if len(defs) >= 2:
                    break
            if len(defs) >= 2:
                break
        if defs:
            return "Förklaring (Wiktionary): " + " / ".join(defs)
    except Exception:
        pass
    return ""


def lookup_lexin(surface_form: str, lemma: str) -> tuple[str, str, str]:
    """Returns (explanation, resolved_lemma, direct_lexin_url)."""
    index = load_lexicon_index()
    search_pool = list(dict.fromkeys([lemma.lower()] + _candidate_lemmas(surface_form)))

    if index:
        for cand in search_pool:
            if cand in index:
                direct_url = f"http://lexin2.nada.kth.se/lexin/#searchinfo=to,swe_swe,{quote(cand)};"
                return index[cand][0], cand, direct_url

    # Fallback to Swedish Wiktionary if not found in local XML
    for cand in search_pool[:4]:
        wiki_text = _lookup_sv_wiktionary(cand)
        if wiki_text:
            direct_url = f"http://lexin2.nada.kth.se/lexin/#searchinfo=to,swe_swe,{quote(cand)};"
            return wiki_text, cand, direct_url

    best_lemma = search_pool[1] if len(search_pool) > 1 else lemma.lower()
    direct_url = f"http://lexin2.nada.kth.se/lexin/#searchinfo=to,swe_swe,{quote(best_lemma)};"
    return (
        f"Ingen exakt träff för '{best_lemma}' i ordlistan – öppna fullständig post i Lexin nedan.",
        best_lemma,
        direct_url,
    )


def lookup_selection(selected_text: str, paragraph: str) -> dict:
    nlp = load_nlp()
    clean_sel = selected_text.strip(" .,!?;:\"”’()[]–—-")
    doc = nlp(clean_sel)

    if len(doc) == 1:
        token = doc[0]
        raw_lemma = token.lemma_.lower() if token.lemma_ else clean_sel.lower()
        initial_lemma = raw_lemma or clean_sel.lower()
        pos = POS_LABELS_SV.get(token.pos_, token.pos_ or "Ord")
    else:
        initial_lemma = clean_sel.lower()
        pos = "Uttryck / Fras"

    para_doc = nlp(paragraph)
    matching_sentence = paragraph
    for sent in para_doc.sents:
        if clean_sel.lower() in sent.text.lower():
            matching_sentence = sent.text.strip()
            break

    explanation, resolved_lemma, lexin_url = lookup_lexin(clean_sel.lower(), initial_lemma)

    return {
        "surface_form": clean_sel,
        "lemma": resolved_lemma,
        "pos": pos,
        "meaning": explanation,
        "lexin_url": lexin_url,
        "sentence": matching_sentence,
    }