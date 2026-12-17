"""How it works: the legal map (rule, source, what the prototype does), rendered from docs/how-it-works.md
so the app and the document never disagree."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # for `import state`

import streamlit as st  # noqa: E402

import state  # noqa: E402

DOC = Path(__file__).resolve().parents[2] / "docs" / "how-it-works.md"

st.set_page_config(page_title="How it works", page_icon="🎟️", layout="wide")
state.current_user()

st.title("How it works")
if DOC.exists():
    text = DOC.read_text(encoding="utf-8")
    st.markdown(text.removeprefix("# How it works\n"))  # the page title replaces the document's own
else:
    st.info("How it works: docs/how-it-works.md is not written yet.")
