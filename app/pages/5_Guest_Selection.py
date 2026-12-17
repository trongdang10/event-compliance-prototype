"""Guest Selection (R5, secondary flow): build a guest list from the fair ranking. The fair top N
per tier is picked by default; anyone else is a strategic pick and needs a reason."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # for `import state`

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

import state  # noqa: E402
from eventcomp import store, workflow  # noqa: E402
from eventcomp.generator import TOPICS  # noqa: E402
from eventcomp.models import EventStatus, Tier  # noqa: E402
from eventcomp.review import invitations_allowed, review_triggers  # noqa: E402

DEFAULT_COUNTS = {Tier.EMPLOYEE: 5, Tier.TEAM_LEAD: 2, Tier.MANAGER: 1, Tier.BOARD: 0}

st.set_page_config(page_title="Guest Selection", page_icon="🎟️", layout="wide")
state.current_user()
ds = state.get_dataset()
conn = state.get_conn()

st.title("Guest Selection")
st.caption("Suggests guests who were invited least in the last 12 months (ties: most budget left). "
           "Orange and red guests are shown, red ones at the bottom.")
st.caption(workflow.SHARE_CAPTION)
state.show_flash()

planned = sorted((e for e in ds.events if e.status == EventStatus.PLANNED), key=lambda e: (e.date, e.title))
if not planned:
    st.info("There are no planned events. Create one on the Events page.")
    st.stop()
events = {e.id: e for e in planned}
event_id = st.selectbox("Event", list(events), key="event",
                        format_func=lambda i: f"{events[i].title} · {events[i].date:%d %b %Y}")
event = events[event_id]
invited_now = len(ds.invitations_for_event(event.id))
st.caption(f"{event.city} ({event.macro_region}) · {event.format.value} · host: "
           f"{ds.org(event.host_organisation_id).name} · {invited_now} invitation(s) so far")

columns = st.columns(len(Tier))
tier_counts = {tier: int(columns[k].number_input(tier.label, min_value=0, max_value=50, value=DEFAULT_COUNTS[tier],
                                                 step=1, key=f"n-{tier.value}"))
               for k, tier in enumerate(Tier)}
topic_filter = st.checkbox(f"Only guests interested in {TOPICS.get(event.topic, event.topic)}", key="topic")
if not any(tier_counts.values()):
    st.info("Choose how many guests you need per tier.")
    st.stop()

rows = workflow.selection_candidates(ds, event, tier_counts, state.today(), topic_filter)
if not rows:
    st.info("No eligible guests for these tiers.")
    st.stop()
by_id = {r.candidate.guest.id: r for r in rows}
st.subheader("Suggestions")
st.caption("“Fair pick” marks the top of the ranking for each tier; the rows below it can be picked as strategic.")
st.dataframe(pd.DataFrame([{
    "Rank": r.rank, "Fair pick": "✓" if r.fair else "", "Name": r.candidate.guest.name,
    "Organisation": ds.org(r.candidate.guest.organisation_id).name, "Tier": r.candidate.guest.tier.label,
    "Invitations (12 months)": r.candidate.invitations_12m, "Used €": round(r.candidate.used_eur, 2),
    "This event €": round(r.this_event_eur, 2), "Limit €": round(r.candidate.limit_eur, 2),
    "Usage": f"{r.ratio:.0%}", "Light": state.LIGHT_LABELS[r.candidate.light],
    "Action": state.action_label(r.action)} for r in rows]), hide_index=True, width="stretch")


def label(gid: str) -> str:
    r = by_id[gid]
    return f"{r.candidate.guest.name} ({r.candidate.guest.tier.label})" + ("" if r.fair else " · strategic")


# The key changes with the inputs, so the picks start from the fair ranking again whenever it changes.
signature = "-".join([event.id, str(invited_now), str(int(topic_filter))] + [str(tier_counts[t]) for t in Tier])
picked = st.multiselect("Guests to invite", list(by_id), default=[gid for gid, r in by_id.items() if r.fair],
                        format_func=label, key=f"picks-{signature}")

picks: list[workflow.Pick] = []
for gid in picked:
    r = by_id[gid]
    if r.fair:
        picks.append(workflow.Pick(gid))
        continue
    with st.container(border=True):
        st.markdown(f"**{r.candidate.guest.name}** is rank {r.rank} among {r.candidate.guest.tier.label} guests, "
                    f"outside the fair top {tier_counts[r.candidate.guest.tier]}. A strategic pick needs a reason.")
        strategic = st.checkbox("Strategic pick", key=f"strategic-{gid}")
        reason = st.text_input("Reason", key=f"reason-{gid}")
    picks.append(workflow.Pick(gid, strategic, reason))

if st.button("Create invitations", type="primary", key="create", disabled=not picks):
    plan = workflow.plan_selection(ds, event, rows, picks, state.now())
    if not invitations_allowed(plan.review_status):
        st.error("Compliance must approve this event before invitations can be created: "
                 + "; ".join(review_triggers(event, ds.settings)) + ". Nothing was saved.")
    elif plan.needs_reason:
        st.error("Strategic picks need the “Strategic pick” box and a reason: "
                 f"{', '.join(g.name for g in plan.needs_reason)}. Nothing was saved.")
    else:
        store.upsert_invitations(conn, plan.created)
        strategic_count = sum(i.strategic for i in plan.created)
        state.flash(f"Created {len(plan.created)} invitation(s), {strategic_count} strategic. No email is sent.")
        if plan.needs_approval:
            state.flash_names("Not invited: orange or red, needs an approval", [g.name for g in plan.needs_approval],
                              "warning")
        if plan.blocked:
            state.flash_names("Not invited: blocked by the hard block", [g.name for g in plan.blocked], "error")
        st.rerun()
