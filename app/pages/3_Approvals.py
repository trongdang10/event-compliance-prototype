"""Approvals (R6'): four-eyes decisions on exceptions. Orange and red cases need two approvals, a Team
Lead and Compliance, from two different people; nobody decides their own request. Records are append-only."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # for `import state`

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

import state  # noqa: E402
from eventcomp import store, workflow  # noqa: E402
from eventcomp.approvals import ApprovalError, decide, missing_roles  # noqa: E402
from eventcomp.models import Decision, Role  # noqa: E402
from eventcomp.review import review_event, review_triggers, reviewable_events  # noqa: E402

st.set_page_config(page_title="Approvals", page_icon="🎟️", layout="wide")
user, role = state.current_user()
ds = state.get_dataset()
conn = state.get_conn()

st.title("Approvals")
st.caption(f"Signed in as **{user}** ({state.ROLE_LABELS[role]}). Orange and red cases need two approvals: a Team "
           "Lead and Compliance, two different people, neither of them the requester.")
state.show_flash()


def describe(req) -> tuple[str, str]:
    target = workflow.request_target(ds, req)
    if target is None:
        return req.invitation_id, "unknown event"
    event, guest = target
    return f"{guest.name} ({ds.org(guest.organisation_id).name})", f"{event.title} · {event.date:%d %b %Y}"


tab_guests, tab_reviews, tab_queue = st.tabs(["Guest approvals", "Event reviews", "Compliance queue"])

with tab_guests:
    if role == Role.ORGANISER:
        st.info("Organisers request approvals on the Check Guest List page. Switch the role in the sidebar to "
                "Team Lead or Compliance to decide.")
        pending = workflow.open_requests(ds)  # each request once, however many roles still have to decide
        st.subheader(f"Pending requests ({len(pending)})")
        if pending:
            st.dataframe(pd.DataFrame([{"Guest": describe(r)[0], "Event": describe(r)[1],
                                        "Light": state.LIGHT_LABELS[r.light], "Reason": r.reason,
                                        "Requested by": r.requested_by,
                                        "Decided by": workflow.decided_by_text(workflow.decisions_on(r, ds.decisions)),
                                        "Waiting for": workflow.role_names(missing_roles(r, ds.decisions)),
                                        "Created at": r.created_at} for r in pending]),
                         hide_index=True, width="stretch")
    else:
        pending = workflow.pending_requests(ds, role)
        st.subheader(f"Waiting for {state.ROLE_LABELS[role]} ({len(pending)})")
        if not pending:
            st.success("Nothing to decide.")
        for req in sorted(pending, key=lambda r: r.created_at):
            guest_text, event_text = describe(req)
            with st.container(border=True):
                st.markdown(f"{state.LIGHT_LABELS[req.light]} **{guest_text}** · {event_text}")
                st.markdown(f"Reason: {req.reason}")
                st.caption(f"Requested by {req.requested_by} on {req.created_at:%d %b %Y %H:%M}")
                given = workflow.decisions_on(req, ds.decisions)
                if given:
                    st.caption(f"Already decided: {workflow.decided_by_text(given)}")
                left, right, _ = st.columns([1, 1, 4])
                choice = None
                if left.button("Approve", key=f"approve-{req.id}", type="primary"):
                    choice = Decision.APPROVED
                if right.button("Reject", key=f"reject-{req.id}"):
                    choice = Decision.REJECTED
                if choice is not None:
                    try:
                        decision = decide(req, ds.decisions, user, role, choice, state.now())
                    except ApprovalError as err:  # includes FourEyesViolation
                        st.error(str(err))
                    else:
                        store.append_decision(conn, decision)
                        state.flash(f"{choice.value.capitalize()}: {guest_text}.")
                        st.rerun()

    moot = workflow.moot_requests(ds)
    if moot:
        st.subheader(f"No longer needed ({len(moot)})")
        st.caption("Undecided requests that nobody has to decide any more. They stay on record (append-only).")
        st.dataframe(pd.DataFrame([{"Guest": describe(r)[0], "Event": describe(r)[1],
                                    "Light": state.LIGHT_LABELS[r.light], "Reason": r.reason,
                                    "Requested by": r.requested_by, "Why not needed": why}
                                   for r, why in moot]), hide_index=True, width="stretch")

    st.subheader("History")
    # One row per decision. The decision comes first, so it stays visible on narrow screens (review 2026-12-01).
    by_id = {r.id: r for r in ds.requests}
    rows = [{"Guest": describe(by_id[d.request_id])[0], "Event": describe(by_id[d.request_id])[1],
             "Light": state.LIGHT_LABELS[by_id[d.request_id].light], "Decision": d.decision.value,
             "Decided by": d.approver, "Role": state.ROLE_LABELS[d.approver_role], "Decided at": d.decided_at,
             "Reason": by_id[d.request_id].reason, "Requested by": by_id[d.request_id].requested_by,
             "Requested at": by_id[d.request_id].created_at}
            for d in sorted(ds.decisions, key=lambda d: d.decided_at) if d.request_id in by_id]
    if rows:
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    else:
        st.caption("No decisions yet.")

with tab_reviews:
    st.subheader("Event reviews")
    st.caption("Leisure events and events above the hospitality cap need a Compliance review before invitations can "
               "be created. The person who created the event cannot review it.")
    to_review = reviewable_events(ds)
    if to_review:
        st.dataframe(pd.DataFrame([{"Event": e.title, "Date": e.date, "Purpose": e.purpose.label,
                                    "Triggers": "; ".join(triggers), "Review": status, "Created by": e.created_by}
                                   for e, triggers, status in to_review]), hide_index=True, width="stretch")
    else:
        st.caption("No planned event needs a review.")
    if role == Role.COMPLIANCE:
        for e, triggers, status in to_review:
            if status != "pending":
                continue
            with st.container(border=True):
                st.markdown(f"**{e.title}** · {e.date:%d %b %Y} · {e.purpose.label}")
                st.markdown("Why: " + "; ".join(triggers))
                reason = st.text_input("Reason for the decision", key=f"review-reason-{e.id}")
                left, right, _ = st.columns([1, 1, 4])
                choice = None
                if left.button("Approve", key=f"review-approve-{e.id}", type="primary"):
                    choice = Decision.APPROVED
                if right.button("Reject", key=f"review-reject-{e.id}"):
                    choice = Decision.REJECTED
                if choice is not None:
                    try:
                        review = review_event(e, user, role, choice, reason, state.now(), ds.settings)
                    except ApprovalError as err:  # includes FourEyesViolation
                        st.error(str(err))
                    else:
                        store.append_event_review(conn, review)
                        state.flash(f"{choice.value.capitalize()}: {e.title}.")
                        st.rerun()

with tab_queue:
    st.subheader("Compliance queue")
    st.caption("Everything Compliance has to look at in the chosen year.")
    st.caption(workflow.SHARE_CAPTION)
    years = workflow.data_years(ds) or [state.today().year]
    default_year = workflow.default_year(ds, state.today())
    queue_year = st.selectbox("Calendar year", years, index=years.index(default_year) if default_year in years else 0,
                              key="queue_year")
    queue = workflow.compliance_queue(ds, queue_year)

    st.subheader(f"Open red requests ({len(queue.red_requests)})")
    if queue.red_requests:
        st.dataframe(pd.DataFrame([{"Guest": describe(r)[0], "Event": describe(r)[1], "Reason": r.reason,
                                    "Requested by": r.requested_by,
                                    "Decided by": workflow.decided_by_text(workflow.decisions_on(r, ds.decisions)),
                                    "Waiting for": workflow.role_names(missing_roles(r, ds.decisions))}
                                   for r in queue.red_requests]), hide_index=True, width="stretch")
    else:
        st.caption("No open red requests.")

    st.subheader(f"Events waiting for a review ({len(queue.event_reviews)})")
    if queue.event_reviews:
        st.dataframe(pd.DataFrame([{"Event": e.title, "Date": e.date, "Purpose": e.purpose.label,
                                    "Triggers": "; ".join(review_triggers(e, ds.settings)), "Created by": e.created_by}
                                   for e in queue.event_reviews]), hide_index=True, width="stretch")
    else:
        st.caption("No event waits for a review.")

    st.subheader(f"Retroactive breaches ({len(queue.breaches)})")
    if queue.breaches:
        st.dataframe(pd.DataFrame([{
            "Guest": r.guest.name, "Event": ds.event(r.breach.event_id).title,
            "Light": f"{state.LIGHT_LABELS[r.breach.light_before]} → {state.LIGHT_LABELS[r.breach.light_after]}",
            "Used before €": round(r.breach.used_before, 2), "Used after €": round(r.breach.used_after, 2),
            "Cause": r.cause} for r in queue.breaches]), hide_index=True, width="stretch")
        st.caption("Every guest whom a held event of this year pushed over the limit, including events whose lists "
                   "were not checked by this tool. The Dashboard tile counts only invitations this tool checked.")
    else:
        st.caption("No retroactive breaches.")

    st.subheader(f"Hospitality above the cap ({len(queue.hospitality_over_cap)})")
    if queue.hospitality_over_cap:
        st.dataframe(pd.DataFrame([{"Event": h.event.title, "Date": h.event.date,
                                    "Per attendee €": round(h.per_attendee_eur, 2), "Cap €": round(h.cap_eur, 2)}
                                   for h in queue.hospitality_over_cap]), hide_index=True, width="stretch")
    else:
        st.caption("No held event is above the hospitality cap.")
