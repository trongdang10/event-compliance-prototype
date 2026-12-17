"""Shared page helpers: database connection, dataset loading, the demo user and role, labels.

Pages import this module as `state` (each page puts the app/ folder on sys.path first). The
database path comes from the EVENTCOMP_DB environment variable (default data/demo.sqlite).
"""
from __future__ import annotations

import datetime
import os
import sqlite3

import streamlit as st

from eventcomp.lights import Action
from eventcomp.models import Dataset, Light, Role
from eventcomp.store import SchemaOutdatedError, connect, load_dataset
from eventcomp.workflow import ACTION_LABELS, ROLE_LABELS

DB_PATH = os.environ.get("EVENTCOMP_DB", "data/demo.sqlite")

LIGHT_LABELS = {Light.GREEN: "🟢 Green", Light.YELLOW: "🟡 Yellow", Light.ORANGE: "🟠 Orange", Light.RED: "🔴 Red"}
DEFAULT_USER = "Anna Organiser"


def db_path() -> str:
    """Read at call time, so tests can point each run at their own database."""
    return os.environ.get("EVENTCOMP_DB", DB_PATH)


@st.cache_resource
def _connection(path: str) -> sqlite3.Connection:
    return connect(path)


def get_conn() -> sqlite3.Connection:
    # Caught here, outside the cached function, so the error text is never cached or replayed.
    try:
        return _connection(db_path())
    except SchemaOutdatedError as err:
        st.error(str(err))
        st.stop()


def get_dataset() -> Dataset:
    """Loaded fresh on every rerun, so every page shows what is stored."""
    return load_dataset(get_conn())


def today() -> datetime.date:
    return datetime.date.today()


def now() -> datetime.datetime:
    return datetime.datetime.now().replace(microsecond=0)


def current_user() -> tuple[str, Role]:
    """Demo stand-in for a login: name and role in the sidebar, kept across pages."""
    ss = st.session_state
    ss.setdefault("_user_name", DEFAULT_USER)
    ss.setdefault("_user_role", Role.ORGANISER)
    roles = list(Role)
    with st.sidebar:
        st.subheader("Demo user")
        name = st.text_input("Your name", value=ss["_user_name"], key="user_name")
        role = st.selectbox("Role", roles, index=roles.index(ss["_user_role"]), key="user_role",
                            format_func=lambda r: ROLE_LABELS[Role(r)])
        st.caption("No real login: pick a name and role to try the four-eyes approvals.")
    ss["_user_name"], ss["_user_role"] = name, Role(role)
    return name.strip(), Role(role)


FLASH_INLINE_NAMES = 5  # longer name lists go into an expander, not into the message


def flash(message: str, kind: str = "success", details: list[str] | None = None) -> None:
    """Show a message on the next run (after st.rerun); `details` go into an expander below it."""
    st.session_state.setdefault("_flash", []).append((kind, message, details or []))


def flash_names(label: str, names: list[str], kind: str) -> None:
    """'Label (n): a, b' for a few names; 'Label (n)' plus an expander for many."""
    if len(names) <= FLASH_INLINE_NAMES:
        flash(f"{label} ({len(names)}): {', '.join(names)}", kind)
    else:
        flash(f"{label} ({len(names)})", kind, names)


def show_flash() -> None:
    for kind, message, details in st.session_state.pop("_flash", []):
        getattr(st, kind)(message)
        if details:
            with st.expander(f"Show the {len(details)} names"):
                st.write(", ".join(details))


def action_label(action: Action) -> str:
    return ACTION_LABELS[action]


def eur(amount: float) -> str:
    return f"€{amount:,.2f}"
