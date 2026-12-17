"""Post-Event (R4): import the check-in list (event -> held) and the invoice (event -> settled),
add walk-ins and see who became a retroactive breach. All numbers come from the engine."""
import io
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # for `import state`

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

import state  # noqa: E402
from eventcomp import store, workflow  # noqa: E402
from eventcomp.excel_io import ImportFormatError, read_checkin, read_invoice  # noqa: E402
from eventcomp.ledger import event_entries  # noqa: E402
from eventcomp.models import EventStatus, InvitationStatus as St  # noqa: E402
from eventcomp.postevent import add_walk_in, apply_checkin, apply_invoice  # noqa: E402
from eventcomp.reports import attended_without_confirmation  # noqa: E402

st.set_page_config(page_title="Post-Event", page_icon="🎟️", layout="wide")
state.current_user()
ds = state.get_dataset()
conn = state.get_conn()

st.title("Post-Event")
st.caption("After the event, import the check-in list and then the invoice. Nobody ticks guests by hand: "
           "the files update the ledger, and guests who move over their limit are flagged.")
state.show_flash()

choices = workflow.post_event_choices(ds, state.today())
if not choices:
    st.info("There are no events to check.")
    st.stop()
events = {e.id: e for e in choices}
event_id = st.selectbox("Event", list(events), key="event",
                        format_func=lambda i: f"{events[i].title} · {events[i].date:%d %b %Y} · {events[i].status.value}")
event = events[event_id]
invs = ds.invitations_for_event(event.id)
st.caption(f"{event.city} ({event.macro_region}) · status **{event.status.value}** · {len(invs)} invitation(s)")

# Guests who had declined but were on the check-in list: known from the stored invitations.
declined = workflow.declined_but_attended(invs)

# --- 1. check-in -----------------------------------------------------------------------------------
st.subheader("1 · Check-in list")
upload = st.file_uploader("Check-in list (Excel, .xlsx)", type=["xlsx"], key=f"checkin-{event.id}",
                          help="One column: Email. Everyone on the list attended.")
attended_ids: set[str] = set()
unmatched: list[str] = []
if upload is not None:
    try:
        attended_ids, unmatched = read_checkin(io.BytesIO(upload.getvalue()), ds.guests)
    except ImportFormatError as err:
        st.error(str(err))
        upload = None
if event.status == EventStatus.SETTLED:
    st.caption("The event is settled, so the check-in can no longer change. Walk-ins can still be added.")
elif upload is not None:
    st.caption(f"{len(attended_ids)} known guest(s) on the list, {len(unmatched)} unknown email(s).")
    if st.button("Import check-in", type="primary", key="import_checkin"):
        result = apply_checkin(event, invs, attended_ids)
        store.upsert_event(conn, result.event)
        store.upsert_invitations(conn, result.invitations)
        store.delete_invitations(conn, result.removed_walk_in_ids)
        state.flash(f"Check-in imported: “{event.title}” is now held. Costs are provisional until the invoice is in.")
        st.rerun()

if event.status == EventStatus.PLANNED:
    st.info("Upload the check-in list and import it to see attendance and retroactive breaches.")
    st.stop()

st.caption(workflow.SHARE_CAPTION)  # the tables below show per-guest amounts
hospitality = workflow.actual_hospitality_per_attendee(event, invs)
if hospitality is not None:
    st.metric("Hospitality per attendee", state.eur(hospitality),
              help=f"Cap: {state.eur(ds.settings.hospitality_cap_per_person_eur)} per person (Settings)")
    if workflow.hospitality_over_cap(event, invs, ds.settings) is not None:
        st.warning("Above the hospitality cap: listed in the Compliance queue.")

counts = Counter(i.status for i in invs)
st.markdown(f"**{counts[St.ATTENDED]} attended** · **{counts[St.NO_SHOW]} no-show** · "
            f"{counts[St.INVITED]} invited but never registered · {counts[St.DECLINED]} declined")
if unmatched:
    st.warning(f"{len(unmatched)} email(s) on the check-in list match no known guest: {', '.join(unmatched)}")
if declined:
    names = ", ".join(sorted(ds.guest(gid).name for gid in declined))
    st.warning(f"Declined but attended ({len(declined)}): {names}. They are charged and counted in the split; "
               "please review.")

unconfirmed = attended_without_confirmation(invs)
st.subheader(f"Attended without a policy confirmation ({len(unconfirmed)})")
st.caption("They have not confirmed that attending complies with their bank's gift policy.")
if unconfirmed:
    st.dataframe(pd.DataFrame([{
        "Guest": ds.guest(i.guest_id).name, "Email": ds.guest(i.guest_id).email,
        "Organisation": ds.org(ds.guest(i.guest_id).organisation_id).name, "Tier": ds.guest(i.guest_id).tier.label}
        for i in sorted(unconfirmed, key=lambda i: ds.guest(i.guest_id).name)]), hide_index=True, width="stretch")

invited_ids = {i.guest_id for i in invs}
not_invited = sorted(attended_ids - invited_ids, key=lambda gid: ds.guest(gid).name)
if not_invited:
    st.subheader(f"On the list without an invitation ({len(not_invited)})")
    st.caption("Add them as walk-ins: they are charged and counted in the split.")
    for gid in not_invited:
        g = ds.guest(gid)
        left, right = st.columns([4, 1])
        left.markdown(f"**{g.name}** · {ds.org(g.organisation_id).name} · {g.tier.label} · {g.email}")
        if right.button("Add as attendee", key=f"walkin-{gid}"):
            store.upsert_invitations(conn, [add_walk_in(event, gid, state.now())])
            state.flash(f"{g.name} added as a walk-in.")
            st.rerun()

rows = workflow.post_event_breaches(ds, event, declined)
st.subheader(f"Retroactive breaches ({len(rows)})")
if rows:
    st.caption("Guests who moved to orange or red because of this event, compared with their budget before it.")
    st.dataframe(pd.DataFrame([{
        "Guest": r.guest.name, "Email": r.guest.email, "Organisation": ds.org(r.guest.organisation_id).name,
        "Tier": r.guest.tier.label,
        "Light": f"{state.LIGHT_LABELS[r.breach.light_before]} → {state.LIGHT_LABELS[r.breach.light_after]}",
        "Used before €": round(r.breach.used_before, 2), "Used after €": round(r.breach.used_after, 2),
        "Cause": r.cause} for r in rows]), hide_index=True, width="stretch")
else:
    st.success("Nobody moved to orange or red because of this event.")

# --- 2. invoice ------------------------------------------------------------------------------------
st.subheader("2 · Invoice")
invoice = st.file_uploader("Invoice (Excel, .xlsx)", type=["xlsx"], key=f"invoice-{event.id}",
                           help="Sheet Costs (Item, Amount EUR) with either the rows Fixed costs and Variable per head, "
                                "or category rows: Venue and content, Hospitality, Side program, "
                                "Hospitality per head, Side program per head. Optional sheet Individual "
                                "(Email, Amount EUR) for travel and hotel.")
if invoice is not None and st.button("Import invoice", type="primary", key="import_invoice"):
    try:
        data = read_invoice(io.BytesIO(invoice.getvalue()))
        individual, unknown = workflow.invoice_by_guest(data, ds.guests)
        if unknown:
            raise ValueError(f"Individual costs listed for unknown emails: {', '.join(unknown)}")
        settled, updated = apply_invoice(event, invs, data.fixed_eur, data.variable_eur, individual,
                                         settings=ds.settings, fixed_by_category=data.fixed_by_category,
                                         per_head_by_category=data.per_head_by_category)
    except (ImportFormatError, ValueError) as err:
        st.error(f"{err} Nothing was saved.")
    else:
        store.upsert_event(conn, settled)
        store.upsert_invitations(conn, updated)
        state.flash(f"Invoice imported: “{event.title}” is settled and its numbers are final.")
        st.rerun()

st.subheader("Ledger for this event")
st.caption("Provisional until the invoice is in; settled afterwards. A settled event keeps the cost split it was "
           "settled with, even if the settings change later.")
entries = event_entries(event, invs, ds.settings)
if entries:
    st.dataframe(pd.DataFrame([{
        "Guest": ds.guest(x.guest_id).name, "Email": ds.guest(x.guest_id).email, "Kind": x.kind.value,
        "Amount €": round(x.amount_eur, 2), "Basis": x.basis.value} for x in entries]),
        hide_index=True, width="stretch")
else:
    st.caption("No costs are charged: nobody attended.")
