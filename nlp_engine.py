# nlp_engine.py
# -------------
# This file is the "brain" behind the word-lookup popup. When the user clicks
# a word in the article, app.py calls `lookup_selection()` here, and this
# module figures out:
#   1. What "base form" (dictionary form) the word probably has, e.g. the
#      word "hundarna" (the dogs) comes from "hund" (dog).
#   2. What type of word it is (noun, verb, adjective, ...).
#   3. What the word actually means, by searching a Swedish-English
#      dictionary file, and falling back to Swedish Wiktionary online if the
#      word isn't found locally.
#   4. What the word means *in this specific sentence*, via a machine
#      translation of the whole sentence (see `_translate_in_context()`).
#      This is a deliberate complement to (3): a dictionary only ever lists
#      a word's generic base-form meaning(s), so it can't tell you that, say,
#      "dödades" here specifically means "were killed" rather than just
#      "die"/"kill". Both are shown to the user side by side - the
#      word-by-word Lexin/Folkets lookup is never replaced, only extended.
#
# "NLP" stands for Natural Language Processing - techniques for getting a
# computer to understand human language. Here we use a library called spaCy
# to do grammatical analysis of Swedish text.

import re  # Regular expressions (not actively used for pattern matching here, but available for text cleanup).
import subprocess  # Lets us run another command (used to auto-download the spaCy language model if missing).
import sys
import urllib.request  # Used to download the dictionary XML file from the internet if we don't have it yet.
import xml.etree.ElementTree as ET  # Used to read/parse the dictionary XML file.
from pathlib import Path
from urllib.parse import quote  # Safely encodes words for use inside URLs (e.g. turning spaces into %20).
import requests  # Used to call the Wiktionary web API.
import spacy  # The NLP library that understands Swedish grammar (word types, base forms, sentences).
import streamlit as st
from bs4 import BeautifulSoup  # Used to strip HTML tags out of Wiktionary's definition text.
from deep_translator import MyMemoryTranslator  # Free machine-translation service, used for contextual translation.

# Translates spaCy's English grammar labels (like "NOUN") into Swedish labels
# that are shown to the user (like "Substantiv"). This covers the full set of
# Universal Dependencies part-of-speech tags spaCy's Swedish model can
# produce, so the popup should never need to fall back to a raw English tag
# (or "Ord") unless the grammar model itself failed to load.
POS_LABELS_SV = {
    "ADJ": "Adjektiv",
    "ADP": "Preposition",
    "ADV": "Adverb",
    "AUX": "Hjälpverb",
    "CCONJ": "Konjunktion",
    "CONJ": "Konjunktion",  # Older Universal Dependencies tag, kept for compatibility.
    "DET": "Determinerare",
    "INTJ": "Interjektion",
    "NOUN": "Substantiv",
    "NUM": "Räkneord",
    "PART": "Partikel",
    "PRON": "Pronomen",
    "PROPN": "Egennamn",
    "PUNCT": "Skiljetecken",
    "SCONJ": "Subjunktion",
    "SYM": "Symbol",
    "VERB": "Verb",
    "X": "Okänd ordklass",
}

# Path to the local copy of the Folkets lexikon (Swedish-English dictionary) XML file.
XML_PATH = Path(__file__).parent / "folkets_sv_en.xml"


# @st.cache_resource keeps the loaded spaCy model in memory and reuses it
# across reruns, since loading an NLP model from disk is slow and we don't
# want to repeat that work every time the page refreshes.
@st.cache_resource
def load_nlp():
    """Load the Swedish spaCy language model, downloading it automatically if needed."""
    try:
        # Try to load the proper medium-sized Swedish model (best quality).
        return spacy.load("sv_core_news_md")
    except OSError:
        # Model isn't installed yet - try to download it now.
        try:
            subprocess.run(
                [sys.executable, "-m", "spacy", "download", "sv_core_news_md"],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return spacy.load("sv_core_news_md")
        except Exception:
            # Last resort: if we can't download the full model (e.g. no
            # internet access), fall back to a bare-bones Swedish pipeline
            # that can at least split text into sentences.
            nlp = spacy.blank("sv")
            if "sentencizer" not in nlp.pipe_names:
                nlp.add_pipe("sentencizer")
            return nlp


@st.cache_resource
def load_lexicon_index() -> dict[str, list[str]]:
    """Parses KTH Folkets/Lexin XML into an instant O(1) dictionary lookup index."""
    # If we don't have the dictionary file locally yet, download it once from
    # KTH's public server and save it next to this script.
    if not XML_PATH.exists():
        try:
            urllib.request.urlretrieve(
                "https://folkets-lexikon.csc.kth.se/folkets/folkets_sv_en_public.xml",
                XML_PATH,
            )
        except Exception:
            # No internet or download failed - just return an empty dictionary
            # so the rest of the app can still work (it will rely on the
            # Wiktionary fallback instead).
            return {}

    # `index` maps a Swedish word -> list of human-readable explanation texts.
    # Using a dict gives us instant ("O(1)") lookups instead of having to
    # search through the whole XML file every time a word is clicked.
    index: dict[str, list[str]] = {}
    tree = ET.parse(XML_PATH)
    root = tree.getroot()

    # Each <word> element in the XML represents one dictionary entry.
    for word_el in root.findall("word"):
        headword = (word_el.get("value") or "").strip().lower()
        if not headword:
            continue

        # Pull out the extra information attached to this word entry.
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

        # Build a nicely formatted, human-readable explanation string from
        # whichever pieces of information are available for this word.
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
            # Some words appear more than once in the dictionary (e.g. with
            # different meanings), so we store a list of explanations per word.
            index.setdefault(headword, []).append(entry_text)

    return index


def _candidate_lemmas(word: str) -> list[str]:
    """Generates candidate Swedish base forms (nouns, verbs, adjectives) in priority order."""
    # Swedish words change their ending depending on grammar (plural, tense,
    # definite form, etc.), but dictionaries only list the base form. Since
    # spaCy's own lemma guess isn't always right (especially for the small
    # fallback model), we also generate our own list of "maybe this is the
    # base form" guesses by stripping common Swedish endings.
    w = word.lower()
    candidates = [w]  # Always include the original word itself as a candidate.

    # Each tuple is (ending_to_remove, replacement_to_add). For example,
    # ("arna", "") turns "hundarna" into "hund" by removing "arna".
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
        # Only try stripping this suffix if the word actually ends with it,
        # and the remaining stem is still long enough to be a real word
        # (avoids turning short words into nonsense).
        if w.endswith(suffix) and len(w) > len(suffix) + 1:
            cand = w[: -len(suffix)] + replacement
            if cand not in candidates:
                candidates.append(cand)

    return candidates


@st.cache_data(ttl=86400, show_spinner=False)  # Cache each word's Wiktionary result for 24 hours (86400 seconds).
def _lookup_sv_wiktionary(term: str) -> str:
    """Fallback lookup from Swedish Wiktionary when a word is absent from Folkets XML."""
    # Identify ourselves to Wiktionary's server (good manners for API requests).
    headers = {"User-Agent": "8SidorLasstudio/1.0 (https://github.com/amirmsn/8sidor_lasstudio)"}
    url = f"https://sv.wiktionary.org/api/rest_v1/page/definition/{quote(term.lower())}"
    try:
        resp = requests.get(url, headers=headers, timeout=5)
        if resp.status_code != 200:
            # Word page doesn't exist on Wiktionary, or some other error - give up quietly.
            return ""
        data = resp.json()
        defs = []
        # The JSON response can contain multiple dictionary entries ("sv" =
        # Swedish-language entries), each with multiple definitions. We only
        # keep the first couple of definitions to keep the popup short.
        for entry in data.get("sv", []):
            for d in entry.get("definitions", []):
                # Wiktionary definitions come as HTML, so we strip the tags
                # and just keep the plain text.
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
        # Network errors, timeouts, bad JSON, etc. - fail silently and let the
        # caller fall back to showing "no match found" instead of crashing.
        pass
    return ""


_CONTEXT_SOURCE_LANG = "sv-SE"
_CONTEXT_TARGET_LANG = "en-GB"
# Rare marker characters wrapped around the clicked word before sending the
# *whole sentence* for translation. MyMemory's translation engine reliably
# leaves bracket-like punctuation untouched, so after translating we can
# search the English output for the same markers and read off whichever
# word(s) ended up between them - giving us the word's translation *as used
# in this sentence* (e.g. "dödades" -> "were killed") instead of a
# context-free, word-in-isolation translation.
_MARK_OPEN = "[["
_MARK_CLOSE = "]]"


@st.cache_data(ttl=86400, show_spinner=False)  # Cache each (word, sentence) translation for 24 hours.
def _translate_in_context(word: str, sentence: str) -> dict:
    """Translates the whole sentence into English via MyMemory (a free
    translation-memory service - no API key needed), which captures the
    clicked word's *contextual* meaning. This complements (doesn't replace)
    the word-by-word Lexin/Folkets lookup above, which only ever returns a
    word's generic, context-free dictionary form(s). Returns an empty dict
    if no translation is available (offline, daily quota exceeded, etc.) so
    the popup can simply skip this section."""
    try:
        translator = MyMemoryTranslator(source=_CONTEXT_SOURCE_LANG, target=_CONTEXT_TARGET_LANG)
    except Exception:
        return {}

    idx = sentence.lower().find(word.lower())
    if idx != -1:
        marked_sentence = (
            sentence[:idx] + _MARK_OPEN + sentence[idx : idx + len(word)] + _MARK_CLOSE + sentence[idx + len(word) :]
        )
        try:
            translated = translator.translate(marked_sentence)
        except Exception:
            translated = None
        if translated and _MARK_OPEN in translated and _MARK_CLOSE in translated:
            start = translated.index(_MARK_OPEN) + len(_MARK_OPEN)
            end = translated.index(_MARK_CLOSE, start)
            word_en = translated[start:end].strip()
            sentence_en = translated.replace(_MARK_OPEN, "").replace(_MARK_CLOSE, "")
            return {"sentence_en": sentence_en, "word_en": word_en}

    # The markers got lost in translation (or the word wasn't found verbatim
    # in the sentence, e.g. due to capitalization) - fall back to two
    # separate, context-free translations rather than showing nothing.
    try:
        sentence_en = translator.translate(sentence) or ""
    except Exception:
        sentence_en = ""
    try:
        word_en = translator.translate(word) or ""
    except Exception:
        word_en = ""
    return {"sentence_en": sentence_en, "word_en": word_en} if (sentence_en or word_en) else {}


def lookup_lexin(surface_form: str, lemma: str) -> tuple[str, str, str]:
    """Returns (explanation, resolved_lemma, direct_lexin_url)."""
    index = load_lexicon_index()
    # Build an ordered, de-duplicated list of words to try looking up: first
    # the lemma spaCy guessed, then all of our own suffix-stripping guesses
    # based on the exact word the user clicked.
    search_pool = list(dict.fromkeys([lemma.lower()] + _candidate_lemmas(surface_form)))

    if index:
        # Try each candidate word against our local dictionary first (fast, offline).
        for cand in search_pool:
            if cand in index:
                direct_url = f"http://lexin2.nada.kth.se/lexin/#searchinfo=to,swe_swe,{quote(cand)};"
                return index[cand][0], cand, direct_url

    # Fallback to Swedish Wiktionary if not found in local XML
    # Only try the first few candidates online to avoid making too many web requests.
    for cand in search_pool[:4]:
        wiki_text = _lookup_sv_wiktionary(cand)
        if wiki_text:
            direct_url = f"http://lexin2.nada.kth.se/lexin/#searchinfo=to,swe_swe,{quote(cand)};"
            return wiki_text, cand, direct_url

    # Nothing found anywhere - tell the user and give them a link to search
    # Lexin manually, using our best guess at the base form.
    best_lemma = search_pool[1] if len(search_pool) > 1 else lemma.lower()
    direct_url = f"http://lexin2.nada.kth.se/lexin/#searchinfo=to,swe_swe,{quote(best_lemma)};"
    return (
        f"Ingen exakt träff för '{best_lemma}' i ordlistan – öppna fullständig post i Lexin nedan.",
        best_lemma,
        direct_url,
    )


def lookup_selection(selected_text: str, paragraph: str) -> dict:
    """Main entry point: given a clicked word and the paragraph it came from,
    return everything needed to show the word-explanation popup."""
    nlp = load_nlp()
    # Strip surrounding punctuation the user might have accidentally selected
    # along with the word (quotes, commas, dashes, etc.).
    clean_sel = selected_text.strip(" .,!?;:\"”’()[]–—-")
    doc = nlp(clean_sel)  # Run the selected text through spaCy's grammar analysis.

    if len(doc) == 1:
        # A single word was selected - ask spaCy for its base form (lemma) and word type (part of speech).
        token = doc[0]
        raw_lemma = token.lemma_.lower() if token.lemma_ else clean_sel.lower()
        initial_lemma = raw_lemma or clean_sel.lower()
        pos = POS_LABELS_SV.get(token.pos_, token.pos_ or "Ord")
    else:
        # Multiple words were selected (a phrase) - we don't try to find a
        # single base form, just label it as an expression/phrase.
        initial_lemma = clean_sel.lower()
        pos = "Uttryck / Fras"

    # Find the specific sentence (within the paragraph) that contains the
    # clicked word, so we can show it as a helpful example sentence.
    para_doc = nlp(paragraph)
    matching_sentence = paragraph
    for sent in para_doc.sents:
        if clean_sel.lower() in sent.text.lower():
            matching_sentence = sent.text.strip()
            break

    explanation, resolved_lemma, lexin_url = lookup_lexin(clean_sel.lower(), initial_lemma)
    context_translation = _translate_in_context(clean_sel, matching_sentence)

    # Package everything together in a dictionary for app.py to display.
    return {
        "surface_form": clean_sel,
        "lemma": resolved_lemma,
        "pos": pos,
        "meaning": explanation,
        "lexin_url": lexin_url,
        "sentence": matching_sentence,
        "context_translation": context_translation,
    }