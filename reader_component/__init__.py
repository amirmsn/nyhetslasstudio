from pathlib import Path
import streamlit.components.v1 as components

_COMPONENT_DIR = Path(__file__).resolve().parent
_article_reader = components.declare_component("article_reader", path=str(_COMPONENT_DIR))


def article_reader(paragraphs: list[str], saved_words: list[str], key: str = None):
    return _article_reader(paragraphs=paragraphs, saved_words=saved_words, key=key, default=None)