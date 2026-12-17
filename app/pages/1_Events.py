"""Events: list, create a new event, and simulate registrations for the demo."""
import datetime
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # for `import state`

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

import state  # noqa: E402
from eventcomp import store, workflow  # noqa: E402
from eventcomp.categories import parts_total
from eventcomp.costs import validate_event  # noqa: E402
from eventcomp.generator import TOPICS  # noqa: E402
from eventcomp.models import (CostCategory, Event, EventFormat, EventPurpose, EventStatus, InvitationStatus,  # noqa: E402
                              OrgType)
from eventcomp.review import review_status  # noqa: E402
from eventcomp.regions import MACRO_REGIONS, macro_region_of  # noqa: E402

st.set_page_config(page_title="Events", page_icon="🎟️", layout="wide")
user, _ = state.current_user()
ds = state.get_dataset()
conn = state.get_conn()

st.title("Events")
state.show_flash()

counts: dict[str, int] = {}
registered: dict[str, int] = {}  # registered at some point: reserves budget (R1)
for i in ds.invitations:
    counts[i.event_id] = counts.get(i.event_id, 0) + 1
    if i.was_registered or i.status == InvitationStatus.REGISTERED:
        registered[i.event_id] = registered.get(i.event_id, 0) + 1
st.dataframe(pd.DataFrame([{
    "Title": e.title, "Date": e.date, "City": e.city, "Format": e.format.value, "Status": e.status.value,
    "Purpose": e.purpose.label,
    "Review": ("—" if e.status != EventStatus.PLANNED  # a review gates invitations: only planned events have one
               or (review := review_status(e, ds.event_reviews, ds.settings)) == "not_needed" else review),
    "Planned invites": e.planned_invites, "Fixed €": e.fixed_costs_eur, "Per head €": e.per_head_variable_eur,
    "Invitations": counts.get(e.id, 0), "Registered": registered.get(e.id, 0)}
    for e in sorted(ds.events, key=lambda e: e.date, reverse=True)]), hide_index=True, width="stretch")

st.subheader("Simulate registrations")
st.caption("Demo stand-in for the registration tool: every invited guest of the event registers, "
           "which reserves their budget (R1).")
planned = {e.id: e for e in sorted(ds.events, key=lambda e: e.date)
           if e.status == EventStatus.PLANNED and counts.get(e.id)}
if planned:
    chosen = st.selectbox("Planned event with invitations", list(planned), key="simulate_event",
                          format_func=lambda i: f"{planned[i].title} · {planned[i].date:%d %b %Y}")
    if st.button("Simulate registrations", key="simulate"):
        changed = workflow.simulate_registrations(ds.invitations_for_event(chosen))
        store.upsert_invitations(conn, changed)
        state.flash(f"{len(changed)} invitation(s) set to registered.")
        st.rerun()
else:
    st.caption("No planned event has invitations yet.")

st.subheader("Create an event")
states = [s for region in MACRO_REGIONS.values() for s in region]
hosts = {o.id: o for o in sorted(ds.organisations, key=lambda o: (o.type != OrgType.HOST_COMPANY, o.name))}
with st.form("new_event"):
    left, right = st.columns(2)
    title = left.text_input("Title", key="new_title")
    date = left.date_input("Date", value=state.today() + datetime.timedelta(days=30), key="new_date")
    city = left.text_input("City", key="new_city")
    federal_state = left.selectbox("Federal state", states, key="new_state")
    host = left.selectbox("Host organisation", list(hosts), key="new_host", format_func=lambda i: hosts[i].name)
    topic = left.selectbox("Topic", list(TOPICS), key="new_topic", format_func=TOPICS.get)
    purpose = left.selectbox("Purpose", list(EventPurpose), index=None, key="new_purpose",
                             format_func=lambda p: EventPurpose(p).label)
    fmt = right.radio("Format", list(EventFormat), key="new_format", horizontal=True,
                      format_func=lambda f: EventFormat(f).value.capitalize())
    planned_invites = right.number_input("Planned invites", min_value=0, value=50, step=1, key="new_planned")
    fixed_venue = right.number_input("Fixed costs: venue and content €", min_value=0.0, value=3000.0, step=100.0,
                                     key="new_fixed_venue")
    fixed_hospitality = right.number_input("Fixed costs: hospitality €", min_value=0.0, value=0.0, step=100.0,
                                           key="new_fixed_hospitality")
    fixed_side = right.number_input("Fixed costs: side program €", min_value=0.0, value=0.0, step=100.0,
                                    key="new_fixed_side")
    per_head_hospitality = right.number_input("Per head: hospitality €", min_value=0.0, value=30.0, step=5.0,
                                              key="new_per_head_hospitality")
    per_head_side = right.number_input("Per head: side program €", min_value=0.0, value=0.0, step=5.0,
                                       key="new_per_head_side")
    gift = right.number_input("Gift value €", min_value=0.0, value=25.0, step=5.0, key="new_gift")
    override = right.checkbox("Set an expected attendance rate for this event", key="new_rate_override")
    rate = right.number_input("Expected attendance rate", min_value=0.0, max_value=2.0, value=0.7, step=0.05,
                              key="new_rate")
    submitted = st.form_submit_button("Create event", key="new_submit")

if submitted:
    event = Event(f"ev-{date.year}-{uuid.uuid4().hex[:6]}", title.strip(), date, city.strip(),
                  macro_region_of(federal_state), host, topic, EventFormat(fmt), int(planned_invites),
                  parts_total({CostCategory.VENUE_CONTENT: float(fixed_venue),
                               CostCategory.HOSPITALITY: float(fixed_hospitality),
                               CostCategory.SIDE_PROGRAM: float(fixed_side)}),
                  parts_total({CostCategory.HOSPITALITY: float(per_head_hospitality),
                               CostCategory.SIDE_PROGRAM: float(per_head_side)}),
                  float(gift), expected_attendance_rate=float(rate) if override else None,
                  purpose=EventPurpose(purpose) if purpose is not None else EventPurpose.TRAINING, created_by=user,
                  fixed_hospitality_eur=float(fixed_hospitality), fixed_side_program_eur=float(fixed_side),
                  per_head_side_program_eur=float(per_head_side))
    errors = validate_event(event)
    if not event.title:
        errors.insert(0, "Title is required.")
    if not event.city:
        errors.insert(0, "City is required.")
    if purpose is None:
        errors.insert(0, "Purpose is required.")
    for message in errors:
        st.error(message)
    if not errors:
        store.upsert_event(conn, event)
        state.flash(f"Created “{event.title}”.")
        st.rerun()
