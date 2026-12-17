"""Check Guest List (main flow, G1): import a host bank's Excel list and check every guest's limit
before invitations go out. All numbers and lights come from the engine (eventcomp.workflow)."""
import io
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # for `import state`

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

import state  # noqa: E402
from eventcomp import store, workflow  # noqa: E402
from eventcomp.approvals import ApprovalError, request_approval  # noqa: E402
from eventcomp.costs import expected_attendance_rate, small_event_warning  # noqa: E402
from eventcomp.excel_io import ImportFormatError, read_guest_list, write_checked_list  # noqa: E402
from eventcomp.lights import Action  # noqa: E402
from eventcomp.models import EventStatus, Light  # noqa: E402
from eventcomp.review import invitations_allowed, review_status, review_triggers  # noqa: E402

st.set_page_config(page_title="Check Guest List", page_icon="🎟️", layout="wide")
user, role = state.current_user()
ds = state.get_dataset()
conn = state.get_conn()

st.title("Check Guest List")
st.caption("Import the guest list the host bank sent. Every person is matched to the ledger and gets a light "
           "before any invitation is created.")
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
st.caption(f"{event.city} ({event.macro_region}) · host: {ds.org(event.host_organisation_id).name} · "
           f"{event.format.value} · purpose {event.purpose.label} · planned invites {event.planned_invites} · "
           f"fixed {state.eur(event.fixed_costs_eur)} · per head {state.eur(event.per_head_variable_eur)} · "
           f"gift {state.eur(event.gift_value_eur)}")

review = review_status(event, ds.event_reviews, ds.settings)
waits_for_review = not invitations_allowed(review)
if review == "approved":
    st.caption("Compliance review: approved")
if waits_for_review:
    st.warning("Compliance must approve this event before invitations can be created: "
               + "; ".join(review_triggers(event, ds.settings)))

warning = small_event_warning(event, ds.settings)
if warning:
    missing_2 = (f", {state.eur(warning.per_head_missing_2)} if 2 are missing"
                 if warning.per_head_missing_2 is not None else "")
    if math.isinf(warning.per_head_missing_1):  # one planned guest: nobody is left to share the costs
        missing_1 = "n/a if the guest is missing (nobody is left to share the costs)"
    else:
        missing_1 = (f"{state.eur(warning.per_head_missing_1)} if 1 is missing "
                     f"(+{warning.increase_pct_missing_1:.0%})")
    st.warning(f"Small event: each absence raises the other guests' cost. Planned cost per guest "
               f"{state.eur(warning.planned_per_guest)} (used for the lights, "
               f"{expected_attendance_rate(event, ds.settings):.0%} expected attendance). "
               f"If all {event.planned_invites} attend: {state.eur(warning.base_per_head)} per guest; "
               f"{missing_1}{missing_2}. All figures include the gift; travel and hotel come on top.")

# One uploader per event: switching the event starts with an empty upload, so a list is never
# checked against an event it was not sent for (review 2026-12-01).
upload = st.file_uploader("Guest list (Excel, .xlsx)", type=["xlsx"], key=f"guest_list-{event.id}",
                          help="Columns: Name, Email, Organisation; optional Gift (yes/no) and Travel cost EUR.")
if upload is None:
    st.info("Upload the guest list to check it.")
    st.stop()
try:
    imported = read_guest_list(io.BytesIO(upload.getvalue()), ds.guests, ds.organisations)
except ImportFormatError as err:
    st.error(str(err))
    st.stop()

# The "No gift" ticks of the previous run (the checkboxes below keep their state because they stay on
# the page once ticked), so the page is computed with the gift removed for these guests. Guests who are
# already invited are shown as stored: their invitation keeps its gift setting.
nogift_prefix = f"nogift-{event.id}-"
no_gift = frozenset(key[len(nogift_prefix):] for key, ticked in st.session_state.items()
                    if isinstance(key, str) and key.startswith(nogift_prefix) and ticked)
checked = workflow.check_guest_list(ds, event, imported, state.today(), no_gift)
counts = workflow.light_counts(checked)
st.markdown(" · ".join(f"**{counts[light]} {light.value}**" for light in Light)
            + f" — {len(checked)} matched, {len(imported.unmatched)} unmatched, "
              f"{len(imported.duplicate_rows)} duplicate")


def status_text(c: workflow.CheckedGuest) -> str:
    if c.already_invited:
        return "Already invited"
    if c.request_status:
        return f"Approval {c.request_status}"
    return ""


def yes(flag: object) -> str:
    return "yes" if flag else ""


gift_column = f"Gift > €{ds.settings.gift_tax_threshold_eur:g}"
st.subheader("Matched guests")
st.dataframe(pd.DataFrame([{
    "Row": c.row.row_number, "Name": c.guest.name, "Organisation": ds.org(c.guest.organisation_id).name,
    "Tier": c.guest.tier.label, "Advisor": yes(c.guest.is_securities_advisor),
    "Public office": yes(c.guest.holds_public_office), "Invitations (12 months)": c.invitations_12m,
    "Used €": round(c.result.used_eur, 2), "This event €": round(c.result.this_event_eur, 2),
    "Limit €": round(c.result.limit_eur, 2), "Usage": f"{c.result.ratio:.0%}",
    "Light": state.LIGHT_LABELS[c.result.light], "Action": state.action_label(c.result.action),
    "Over bank limit": yes(c.bank_warning), gift_column: yes(c.gift_warning),
    "Status": status_text(c)} for c in checked]), hide_index=True, width="stretch")

if imported.unmatched:
    st.subheader("Unmatched rows")
    st.caption("No known guest with this email, or with this name at this organisation. Handle these by hand.")
    st.dataframe(pd.DataFrame([{"Row": u.row_number, "Name": u.name, "Email": u.email,
                                "Organisation": u.organisation, "Reason": u.reason} for u in imported.unmatched]),
                 hide_index=True, width="stretch")
if imported.duplicate_rows:
    st.markdown(f"**Duplicate rows** (the same person appears earlier in the file; counted once): "
                f"{', '.join(str(n) for n in imported.duplicate_rows)}")

flagged = [c for c in checked if c.result.light in (Light.ORANGE, Light.RED)]
use_replacement = {}
if flagged:
    st.subheader("Guests over their limit")
    suggestions = workflow.replacements(ds, event, checked, state.today())
    for c in flagged:
        gid = c.guest.id
        with st.container(border=True):
            st.markdown(f"{state.LIGHT_LABELS[c.result.light]} **{c.guest.name}** · "
                        f"{ds.org(c.guest.organisation_id).name} · {c.guest.tier.label} — used "
                        f"{state.eur(c.result.used_eur)} + this event {state.eur(c.result.this_event_eur)} of "
                        f"{state.eur(c.result.limit_eur)} ({c.result.ratio:.0%}) · {state.action_label(c.result.action)}")
            if c.result.forced_reason:
                st.markdown(f"**{c.result.forced_reason}**")
            if c.replaced_by is not None:  # stored link: never offer a second replacement
                st.success(f"Replaced by {c.replaced_by.name}, who is invited instead.")
                continue
            cand = None if c.already_invited else suggestions.get(gid)  # an invited guest is not replaced
            if cand:
                st.markdown(f"Suggested replacement: **{cand.guest.name}** ({ds.org(cand.guest.organisation_id).name}) · "
                            f"{state.LIGHT_LABELS[cand.light]} · {cand.invitations_12m} invitations in 12 months · "
                            f"{cand.remaining_pct:.0%} of the budget left")
                if st.checkbox("Use replacement", key=f"replace-{gid}"):
                    use_replacement[gid] = cand
            if c.already_invited:
                st.caption("Already invited to this event.")
            elif c.result.action == Action.BLOCKED:
                st.button("Request approval", key=f"request-{gid}", disabled=True)
                st.caption("Hard block is on: orange and red guests cannot be invited (see Settings).")
            elif c.request_status == "pending":
                st.info(workflow.approval_text(c))
            elif c.request_status == "approved" and c.cleared:
                st.success(workflow.approval_text(c))
            else:
                if c.request_status == "rejected":
                    st.warning(f"{workflow.approval_text(c)}. You can ask again with a new reason.")
                elif workflow.outgrown_approval(c):  # approved as orange, now red: ask again
                    st.warning(f"{workflow.approval_text(c)}.")
                if c.result.light == Light.RED:
                    reason = st.text_area("Written justification (at least 20 characters)", key=f"reason-{gid}")
                else:
                    reason = st.text_input("Reason for the exception", key=f"reason-{gid}")
                if st.button("Request approval", key=f"request-{gid}"):
                    try:
                        req = request_approval(c.invitation_id, c.result.light, reason, user, state.now(),
                                               event_id=event.id, guest_id=c.guest.id)
                    except ApprovalError as err:
                        st.error(str(err))
                    else:
                        store.append_request(conn, req)
                        state.flash(f"Approval requested for {c.guest.name} "
                                    f"({workflow.role_names(req.required_roles)} decide).")
                        st.rerun()

noted = [c for c in checked if c.gift_warning or c.bank_warning or c.guest.id in no_gift]
if noted:
    st.subheader("Gift and bank-limit notes")
    st.caption("To stay within a bank's limit you can remove the gift, drop the side program for this guest, "
               "or not invite them. The decision stays with the planner.")
    for c in noted:  # a guest stays listed after the gift is removed, so the box can be unticked again
        with st.container(border=True):
            st.markdown(f"**{c.guest.name}** · {ds.org(c.guest.organisation_id).name} · {c.guest.tier.label}")
            for warning_text in (c.gift_warning and c.gift_warning.text, c.bank_warning and c.bank_warning.text):
                if warning_text:
                    st.markdown(warning_text)
            if c.already_invited:
                st.caption("The gift option applies to new invitations only.")
            else:
                st.checkbox("No gift for this guest", key=f"{nogift_prefix}{c.guest.id}")

st.subheader("Next steps")
st.caption("Creates invitations for green and yellow guests, approved exceptions and chosen replacements. "
           "No email is sent.")
if st.button("Create invitations", type="primary", key="create", disabled=waits_for_review):
    plan = workflow.plan_invitations(ds, event, checked, use_replacement, state.now())
    store.upsert_invitations(conn, plan.created)
    state.flash(f"Created {len(plan.created)} invitation(s).")
    for label, guests, kind in (("Already invited", plan.already_invited, "info"),
                                ("Already replaced", plan.already_replaced, "info"),
                                ("Waiting for approval", plan.waiting_for_approval, "warning"),
                                ("Blocked", plan.blocked, "error")):
        if guests:
            state.flash_names(label, [g.name for g in guests], kind)
    st.rerun()

buffer = io.BytesIO()
write_checked_list(workflow.checked_rows(ds, event, checked, use_replacement), buffer)
st.download_button("Download checked list (Excel)", buffer.getvalue(), file_name=f"checked_{event.id}.xlsx",
                   mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="download")
