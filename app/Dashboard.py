"""Streamlit entry point (`streamlit run app/Dashboard.py`) and the dashboard (screen 1): lights,
retroactive breaches, pending approvals, strategic picks, and status quo vs. system (R5b)."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # for `import state`

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

import state  # noqa: E402
from eventcomp import workflow  # noqa: E402
from eventcomp.models import Light, Tier  # noqa: E402
from eventcomp.settings import PRESET_LABELS, matching_preset  # noqa: E402
from eventcomp.simulation import FairnessReport, fairness_report  # noqa: E402
from eventcomp.store import read_dataset  # noqa: E402

# Categorical slots 1 and 2 of the validated reference palette (dataviz skill): identity only.
SERIES = {"Status quo": "#257de0", "System": "#f47230"}

st.set_page_config(page_title="Event Compliance", page_icon="🎟️", layout="wide")
state.current_user()
ds = state.get_dataset()


@st.cache_data(show_spinner="Replaying this year's events with fair suggestions…")
def report_for(db_file: str, modified: float, year: int) -> FairnessReport:
    """The replay takes a few seconds; it is recomputed only when the database file changes."""
    return fairness_report(read_dataset(db_file), year)


st.title("Event Compliance")
st.caption("Check guest lists against each guest's annual limit, re-check after the event, suggest fair guest lists "
           "and record four-eyes approvals.")
years = workflow.data_years(ds) or [state.today().year]
default = workflow.default_year(ds, state.today())
year = st.selectbox("Calendar year", years, index=years.index(default) if default in years else 0, key="year",
                    help="Opens on the latest year with events, so last year's breaches stay visible in January.")

summary = workflow.dashboard_summary(ds, year)
tiles = st.columns(6)
tiles[0].metric("🟡 Yellow guests", summary.lights[Light.YELLOW], help="Between 80% and 100% of their limit.")
tiles[1].metric("🟠 Orange guests", summary.lights[Light.ORANGE], help="Over the limit, within the tolerance.")
tiles[2].metric("🔴 Red guests", summary.lights[Light.RED], help="Over the limit plus tolerance.")
tiles[3].metric("Retroactive breaches", summary.retroactive_breaches,
                help="Orange or red now on held and settled costs, and worse than the light they were "
                     "invited at (an approved exception counts as accepted, R4).")
tiles[4].metric("Pending approvals", summary.pending_approvals, help="Exceptions waiting for a team lead or Compliance.")
tiles[5].metric("Strategic picks", summary.strategic_picks,
                help="Invitations picked outside the fair ranking, each with a reason (R5).")
more = st.columns(3)
more[0].metric("Event reviews pending", summary.event_reviews_pending,
               help="Planned events waiting for their Compliance review (leisure events, hospitality above the cap).")
more[1].metric(f"Gift > €{ds.settings.gift_tax_threshold_eur:g} (tax)", summary.gift_threshold_crossings,
               help="Guests whose gifts of the year are above the threshold: the tax deduction is lost for all of them.")
more[2].metric("Compliance queue", summary.compliance_queue_items,
               help="Open red requests, pending event reviews, retroactive breaches and hospitality above the cap. "
                    "See the Approvals page.")
st.caption(f"Limits: {PRESET_LABELS[matching_preset(ds.settings)]}")
st.caption("Totals are Muster Invest's share only.")

st.subheader("Status quo vs. system")
st.caption("This year's events replayed with the same number of guests per tier, but chosen by the fair ranking "
           "(fewest invitations in the last 12 months first). Each chart shows how many guests got how many "
           "invitations: the status quo has a long tail of regulars.")
db_file = state.db_path()
report = report_for(db_file, os.path.getmtime(db_file), year)

charts = st.columns(2)
for k, tier in enumerate(Tier):
    dist = {label: report.distribution[side][tier] for label, side in (("Status quo", "status_quo"),
                                                                        ("System", "system"))}
    top = max((n for d in dist.values() for n in d), default=0)
    frame = pd.DataFrame({label: [d.get(n, 0) for n in range(top + 1)] for label, d in dist.items()},
                         index=pd.Index(range(top + 1), name="Invitations per guest"))
    with charts[k % 2]:
        st.markdown(f"**{tier.label}**")
        st.bar_chart(frame, x_label=f"Invitations per guest in {year}", y_label="Guests",
                     color=list(SERIES.values()), stack=False, height=260)

# One row per tier and approach: narrow enough that "Guests over limit" is never cut off.
st.dataframe(pd.DataFrame([{
    "Tier": m.tier.label, "Approach": label, "CV": round(m.cv, 2), "Gini": round(m.gini, 2),
    "Top 10% share": f"{m.top10_share:.0%}", "Guests over limit": m.over_limit}
    for sq, sy in zip(report.metrics["status_quo"], report.metrics["system"])
    for label, m in (("Status quo", sq), ("System", sy))]), hide_index=True, width="stretch")
st.caption("CV and Gini: 0 means everyone in the tier got the same number of invitations. Top 10% share: the "
           "share of invitations that went to the 10% most-invited guests. Over limit: guests whose planned "
           "costs for the year exceed their limit plus tolerance.")
