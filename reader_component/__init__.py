# reader_component/__init__.py
# -----------------------------
# This file turns the custom HTML/JavaScript widget in index.html into a
# reusable Streamlit component we can call from Python, just like any other
# Streamlit element (e.g. st.button()).
#
# Streamlit components work by rendering an isolated <iframe> containing our
# HTML/JS file, and using a small message-passing protocol so that
# JavaScript (in the browser) can send data back to Python.

from pathlib import Path
import streamlit.components.v1 as components

# The folder containing this __init__.py also contains index.html - that's
# the actual front-end code (HTML/CSS/JS) that gets loaded into the iframe.
_COMPONENT_DIR = Path(__file__).resolve().parent
# Registers our component under the internal name "article_reader", pointing
# Streamlit at the folder with our index.html file to serve.
_article_reader = components.declare_component("article_reader", path=str(_COMPONENT_DIR))


def article_reader(paragraphs: list[str], key: str = None):
    """Render the interactive article reader widget.

    `paragraphs` is passed into the JavaScript side as the `args.paragraphs`
    value (see index.html). Whatever the JavaScript sends back via
    `streamlit:setComponentValue` becomes this function's return value
    (or `None` if nothing has been clicked yet, which is the `default`)."""
    return _article_reader(paragraphs=paragraphs, key=key, default=None)