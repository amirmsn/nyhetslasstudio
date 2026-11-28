from pathlib import Path
import streamlit.components.v1 as components

_COMPONENT_DIR = Path(__file__).parent
_reader_func = components.declare_component("article_reader", path=str(_COMPONENT_DIR))


def article_reader(paragraphs: list[str], saved_words: list[str], key=None):
    return _reader_func(
        paragraphs=paragraphs,
        saved_words=saved_words,
        default=None,
        key=key,
    )