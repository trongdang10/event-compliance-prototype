"""Assumptions & Decisions: the problem statement, the assumptions and the decision log, rendered
from the documents in docs/ so the app and the documents never disagree."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # for `import state`

import streamlit as st  # noqa: E402

import state  # noqa: E402

DOCS = Path(__file__).resolve().parents[2] / "docs"
SECTIONS = (("Problem statement", "problem-statement.md"), ("Assumptions and decisions", "assumptions-and-decisions.md"))

st.set_page_config(page_title="Assumptions & Decisions", page_icon="🎟️", layout="wide")
state.current_user()

st.title("Assumptions & Decisions")
for tab, (label, name) in zip(st.tabs([label for label, _ in SECTIONS]), SECTIONS):
    with tab:
        path = DOCS / name
        if path.exists():
            st.markdown(path.read_text(encoding="utf-8"))
        else:
            st.info(f"{label}: docs/{name} is not written yet.")
