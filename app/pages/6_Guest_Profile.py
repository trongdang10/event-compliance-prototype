"""Guest Profile: one person's budget for a calendar year, every ledger entry behind it and every
approval request about them. All numbers come from the engine (workflow.guest_profile)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # for `import state`

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

import state  # noqa: E402
from eventcomp import workflow  # noqa: E402
from eventcomp.approvals import status_of  # noqa: E402
from eventcomp.models import CostCategory  # noqa: E402

st.set_page_config(page_title="Guest Profile", page_icon="🎟️", layout="wide")
state.current_user()
ds = state.get_dataset()

st.title("Guest Profile")
st.caption("Every number traces back to a ledger entry: reserved (registered, event not held yet), "
           "provisional (held, no invoice yet) or settled (final).")
st.caption(workflow.SHARE_CAPTION)

query = st.text_input("Search by name or email", key="search")
if not query.strip():
    st.info("Type a name or an email address.")
    st.stop()
matches = workflow.find_guests(ds, query)
if not matches:
    st.warning("No guest matches this search.")
    st.stop()
guests = {g.id: g for g in matches}
guest_id = st.selectbox(f"Guest ({len(matches)} match{'es' if len(matches) != 1 else ''})", list(guests),
                        format_func=lambda i: f"{guests[i].name} · {guests[i].email} · "
                                              f"{ds.org(guests[i].organisation_id).name}")
this_year = state.today().year
year = st.selectbox("Calendar year", [this_year, this_year - 1, this_year + 1], key="year")

p = workflow.guest_profile(ds, guest_id, year)
g = p.guest
st.subheader(g.name)
st.caption(f"{ds.org(g.organisation_id).name} · {g.tier.label} · {g.email} · region {g.macro_region}")
if g.holds_public_office:
    st.caption("Public office holder: invitations need Compliance approval (R14).")
if g.is_securities_advisor:
    st.caption("Securities advisor")
left, middle, gifts, right, light = st.columns(5)
left.metric("Limit", state.eur(p.limit_eur))
middle.metric(f"Used in {year}", state.eur(p.used_eur))
gifts.metric(f"Gifts in {year}", state.eur(p.gift_total_eur),
             help=f"The tax deduction for all gifts to this person is lost above "
                  f"€{ds.settings.gift_tax_threshold_eur:g} per year.")
right.metric("If all open invitations are accepted", state.eur(p.if_all_accepted_eur),
             help=f"Open invitations to planned events add {state.eur(p.pending_eur)}. Budget is only reserved "
                  "once the guest registers (R1).")
light.metric("Light", state.LIGHT_LABELS[p.light])
if p.bank_limit is not None:
    st.caption(f"Bank's acceptance limit: {state.eur(p.bank_limit.annual_limit_eur)} · Muster Invest share only")

st.subheader(f"Ledger entries in {year}")
if p.entries:
    st.dataframe(pd.DataFrame([{
        "Event": ev.title, "Date": ev.date, "Kind": x.kind.value, "Amount €": round(x.amount_eur, 2),
        "Basis": x.basis.value} for x, ev in p.entries]), hide_index=True, width="stretch")
else:
    st.caption("No entries in this year.")

st.subheader("Cost breakdown")
st.caption("Muster Invest's share per event, by category. The settings decide which categories count toward "
           "the limit.")
if p.breakdown:
    st.dataframe(pd.DataFrame([{
        "Event": r.event.title, "Date": r.event.date, "Basis": r.basis.value,
        **{f"{c.label} €": round(r.by_category[c], 2) for c in CostCategory},
        "Gift €": round(r.gift_eur, 2), "Travel and hotel €": round(r.individual_eur, 2)} for r in p.breakdown]),
        hide_index=True, width="stretch")
else:
    st.caption("No entries in this year.")

st.subheader("Approval requests")
if p.requests:
    st.dataframe(pd.DataFrame([{
        "Event": ev.title, "Light": state.LIGHT_LABELS[r.light], "Reason": r.reason,
        "Requested by": r.requested_by, "Requested at": r.created_at,
        "Decision": status_of(r, list(given)), "Decided by": workflow.decided_by_text(given)}
        for r, given, ev in p.requests]),
        hide_index=True, width="stretch")
else:
    st.caption("No approval requests for this guest.")
