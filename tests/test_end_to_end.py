"""The demo script (docs/demo-script.md) end to end through the engine and the store, without Streamlit.

Numbers follow the full-scale demo dataset (seed 42): 100 guests are invited to the Hannover event
(97 green, the red guest and the second orange guest replaced, the first orange guest approved by two
people), 20 attend, the invoice says 5800 fixed (4800 venue and content, 1000 side program) and 38
hospitality per head. Settled numbers do not move afterwards (D17). The Wine Evening Hamburg needs a
Compliance review before anyone is invited (test_hamburg_flow).
"""
import dataclasses
import datetime
from pathlib import Path

import pytest

from eventcomp.approvals import ApprovalError, FourEyesViolation, MIN_RED_JUSTIFICATION, decide, request_approval
from eventcomp.excel_io import read_checkin, read_guest_list, read_invoice
from eventcomp.generator import DEMO_EVENT_ID, DEMO_LEISURE_EVENT_ID, generate, write_demo_files
from eventcomp.ledger import build_ledger, gift_total
from eventcomp.lights import PUBLIC_OFFICE_REASON
from eventcomp.models import (Basis, Decision, EntryKind, EventStatus, InvitationSource, InvitationStatus as St,
                              Light, Role)
from eventcomp.postevent import apply_checkin, apply_invoice
from eventcomp.reports import bank_report, bank_report_annual_totals, section_37b_rows
from eventcomp.review import review_event, review_status
from eventcomp.store import (append_decision, append_event_review, append_request, connect, load_dataset,
                             save_dataset, save_settings, upsert_event, upsert_invitations)
from eventcomp.workflow import (check_guest_list, dashboard_summary, invoice_by_guest, light_counts,
                                plan_invitations, post_event_breaches, replacements, simulate_registrations)

ROOT = Path(__file__).resolve().parents[1]
DOCS = ["problem-statement.md", "assumptions-and-decisions.md", "integration-architecture.md", "demo-script.md",
        "how-it-works.md"]
AS_OF = datetime.date(2026, 12, 1)
NOW = datetime.datetime(2026, 12, 1, 10, 0)


def shares(ds) -> set[float]:
    return {round(x.amount_eur, 2) for x in build_ledger(ds.events, ds.invitations, ds.settings)
            if x.event_id == DEMO_EVENT_ID and x.kind == EntryKind.SHARE}


def test_demo_script_runs_end_to_end(tmp_path):
    ds = generate(42)
    files = write_demo_files(ds, tmp_path / "demo")
    conn = connect(tmp_path / "demo.sqlite")
    save_dataset(conn, ds)
    event = ds.event(DEMO_EVENT_ID)

    # 3. check the list: 2 orange, 1 red, 1 unmatched row, 1 duplicate row
    imported = read_guest_list(files["guest_list"], ds.guests, ds.organisations)
    checked = check_guest_list(ds, event, imported, AS_OF)
    counts = light_counts(checked)
    assert (counts[Light.ORANGE], counts[Light.RED], len(imported.unmatched), len(imported.duplicate_rows)) == (
        2, 1, 1, 1)
    keep, swap = [c for c in checked if c.result.light == Light.ORANGE]
    (red,) = [c for c in checked if c.result.light == Light.RED]
    # planned cost per guest: 6000 / (100 x 0.70) + 40 + 25 = 150.71 (Muster Invest's share only)
    assert {round(c.result.this_event_eur, 2) for c in checked} == {150.71}

    # replace the red and the second orange guest; keep the first orange guest with a reason
    suggested = replacements(ds, event, checked, AS_OF)
    request = request_approval(keep.invitation_id, Light.ORANGE, "Keynote speaker", "Anna Organiser", NOW)
    append_request(conn, request)
    ds = load_dataset(conn)
    plan = plan_invitations(ds, event, check_guest_list(ds, event, imported, AS_OF),
                            {red.guest.id: suggested[red.guest.id], swap.guest.id: suggested[swap.guest.id]}, NOW)
    upsert_invitations(conn, plan.created)
    assert len(plan.created) == 99 and [g.id for g in plan.waiting_for_approval] == [keep.guest.id]

    # two approvals (R6'): Anna cannot approve her own request; Tom approves as Team Lead; Tom cannot also
    # approve as Compliance; Cora approves as Compliance
    assert request.required_roles == (Role.TEAM_LEAD, Role.COMPLIANCE)
    with pytest.raises(FourEyesViolation):
        decide(request, [], "Anna Organiser", Role.TEAM_LEAD, Decision.APPROVED, NOW)
    tom = decide(request, [], "Tom Teamlead", Role.TEAM_LEAD, Decision.APPROVED, NOW)
    append_decision(conn, tom)
    with pytest.raises(FourEyesViolation, match="same person"):
        decide(request, [tom], "Tom Teamlead", Role.COMPLIANCE, Decision.APPROVED, NOW)
    ds = load_dataset(conn)  # one of two approvals: still waiting for Compliance
    half = plan_invitations(ds, event, check_guest_list(ds, event, imported, AS_OF), {}, NOW)
    assert half.created == [] and [g.id for g in half.waiting_for_approval] == [keep.guest.id]
    append_decision(conn, decide(request, [tom], "Cora Compliance", Role.COMPLIANCE, Decision.APPROVED, NOW))
    ds = load_dataset(conn)
    plan = plan_invitations(ds, event, check_guest_list(ds, event, imported, AS_OF), {}, NOW)
    upsert_invitations(conn, plan.created)
    assert [i.guest_id for i in plan.created] == [keep.guest.id]
    assert sorted(g.id for g in plan.already_replaced) == sorted([red.guest.id, swap.guest.id])

    ds = load_dataset(conn)
    invs = ds.invitations_for_event(DEMO_EVENT_ID)
    assert len(invs) == 100 and sum(i.source == InvitationSource.SUGGESTION for i in invs) == 2
    upsert_invitations(conn, simulate_registrations(invs))

    # 4. after the event: 20 of 100 attended, 20 retroactive breaches
    ds = load_dataset(conn)
    attended, unknown_emails = read_checkin(files["checkin"], ds.guests)
    result = apply_checkin(ds.event(DEMO_EVENT_ID), ds.invitations_for_event(DEMO_EVENT_ID), attended)
    upsert_event(conn, result.event)
    upsert_invitations(conn, result.invitations)
    ds = load_dataset(conn)
    statuses = [i.status for i in ds.invitations_for_event(DEMO_EVENT_ID)]
    assert (statuses.count(St.ATTENDED), statuses.count(St.NO_SHOW), unknown_emails) == (20, 80, [])
    breaches = post_event_breaches(ds, ds.event(DEMO_EVENT_ID), set(result.declined_but_attended))
    assert len(breaches) == 20 and {b.cause for b in breaches} == {"low attendance"}
    # the advisor who goes over the limit after the event because of the no-shows (R4, Compliance queue)
    advisors = [b for b in breaches if b.guest.is_securities_advisor]
    assert advisors and all(b.breach.light_after == Light.RED for b in advisors)
    first = advisors[0]  # the first advisor in the breach table, named in the demo script
    assert (first.guest.name, first.guest.organisation_id) == ("Dörte Hettner", "bank-000")
    assert (round(first.breach.used_before, 2), round(first.breach.used_after, 2)) == (150.71, 365.0)
    assert (first.breach.light_before, first.cause) == (Light.GREEN, "low attendance")
    assert dashboard_summary(ds, 2026).retroactive_breaches == 20

    # 5, shown while the event is held: split among registered guests instead, 6000 / 100 + 40,
    # and nobody is over the limit any more; then back to the default (actual attendees)
    save_settings(conn, dataclasses.replace(ds.settings, allocation_method="registered"))
    ds = load_dataset(conn)
    assert shares(ds) == {round(6000 / 100 + 40, 2)} == {100.0}
    assert post_event_breaches(ds, ds.event(DEMO_EVENT_ID)) == []
    save_settings(conn, dataclasses.replace(ds.settings, allocation_method="attendees"))
    ds = load_dataset(conn)
    assert shares(ds) == {round(6000 / 20 + 40, 2)} == {340.0}

    # the invoice settles the event: 5800 / 20 + 38
    invoice = read_invoice(files["invoice"])
    assert (invoice.fixed_eur, invoice.variable_eur) == (5800.0, 38.0)
    individual, unknown = invoice_by_guest(invoice, ds.guests)
    settled, updated = apply_invoice(ds.event(DEMO_EVENT_ID), ds.invitations_for_event(DEMO_EVENT_ID),
                                     invoice.fixed_eur, invoice.variable_eur, individual, settings=ds.settings,
                                     fixed_by_category=invoice.fixed_by_category,
                                     per_head_by_category=invoice.per_head_by_category)
    upsert_event(conn, settled)
    upsert_invitations(conn, updated)
    ds = load_dataset(conn)
    assert ds.event(DEMO_EVENT_ID).status == EventStatus.SETTLED and unknown == []
    assert shares(ds) == {round(5800 / 20 + 38, 2)} == {328.0}
    ledger = build_ledger(ds.events, ds.invitations, ds.settings)
    gifts_and_shares = {round(sum(x.amount_eur for x in ledger if x.event_id == DEMO_EVENT_ID and x.guest_id == i.guest_id),
                              2) for i in ds.invitations_for_event(DEMO_EVENT_ID) if i.status == St.ATTENDED}
    assert gifts_and_shares == {353.0}  # 328.00 share + 25.00 gift per attendee

    # 5b. the § 37b list: 20 attendees; base = side program 1000 / 100 booked seats + gift 25 = 35.00, tax 30 %
    rows = section_37b_rows(ds, ds.event(DEMO_EVENT_ID))
    assert len(rows) == 20
    assert {(round(r.base_eur, 2), round(r.tax_estimate_eur, 2)) for r in rows} == {(35.0, 10.5)}
    assert {round(r.side_program_eur, 2) for r in rows} == {10.0}

    # the host bank's annual report equals the ledger for the guests it lists (settled and provisional entries)
    report = bank_report(ds, "bank-000", 2026)
    assert report and {r.basis for r in report} <= {Basis.SETTLED, Basis.PROVISIONAL}
    totals = bank_report_annual_totals(report)
    assert totals
    for guest, total in totals:
        in_ledger = sum(x.amount_eur for x in ledger if x.guest_id == guest.id and x.year == 2026
                        and x.basis != Basis.RESERVED)
        assert round(total, 2) == round(in_ledger, 2), guest.name
    hannover = [r for r in report if r.event.id == DEMO_EVENT_ID]
    assert hannover and {round(r.total_eur, 2) for r in hannover} == {353.0}

    # settled numbers are final (D17): switching the method afterwards changes nothing
    save_settings(conn, dataclasses.replace(ds.settings, allocation_method="registered"))
    ds = load_dataset(conn)
    assert shares(ds) == {328.0}
    conn.close()


@pytest.mark.parametrize("name", DOCS)
def test_the_documents_exist(name):
    assert (ROOT / "docs" / name).read_text(encoding="utf-8").strip()


def test_the_readme_has_the_commands():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for command in ('pip install -e ".[dev]"', "python -m eventcomp.generator --db data/demo.sqlite --demo-dir demo "
                    "--seed 42", "--fresh", "streamlit run app/Dashboard.py", "pytest"):
        assert command in readme


def test_hamburg_flow(tmp_path):
    """The leisure event: no invitations before the Compliance review, then 11 invitations; the public office
    holder waits for two approvals with a written justification."""
    ds = generate(42)
    files = write_demo_files(ds, tmp_path / "demo")
    conn = connect(tmp_path / "demo.sqlite")
    save_dataset(conn, ds)
    event = ds.event(DEMO_LEISURE_EVENT_ID)
    imported = read_guest_list(files["guest_list_hamburg"], ds.guests, ds.organisations)
    checked = check_guest_list(ds, event, imported, AS_OF)
    by_name = {c.row.guest.name: c for c in checked}
    assert len(checked) == 12 and (round(by_name["Jonas Albers"].result.this_event_eur, 2) == 142.86)
    assert (by_name["Peter Lang"].result.light, by_name["Peter Lang"].result.forced_reason) == (
        Light.RED, PUBLIC_OFFICE_REASON)
    assert round(by_name["Jonas Albers"].bank_warning.total_eur, 2) == 192.86  # over Regionalbank Elbe-Nord's 150
    assert by_name["Jonas Albers"].result.light == Light.GREEN
    assert by_name["Carla Weber"].gift_warning.total_eur == 55.0  # 30 + 25 > 50: tax deduction lost
    assert by_name["Jonas Albers"].gift_warning is None

    # R12: nothing is created while the review is pending, even for green guests
    assert review_status(event, ds.event_reviews, ds.settings) == "pending"
    pending = plan_invitations(ds, event, checked, {}, NOW)
    assert pending.created == [] and pending.review_status == "pending"

    # the creator cannot review the event; Compliance can
    with pytest.raises(FourEyesViolation):
        review_event(event, "Anna Organiser", Role.COMPLIANCE, Decision.APPROVED, "Fine.", NOW, ds.settings)
    with pytest.raises(ApprovalError):
        review_event(event, "Tom Teamlead", Role.TEAM_LEAD, Decision.APPROVED, "Fine.", NOW, ds.settings)
    append_event_review(conn, review_event(event, "Cora Compliance", Role.COMPLIANCE, Decision.APPROVED,
                                           "Wine tasting for existing clients, hospitality accepted once.", NOW,
                                           ds.settings))
    ds = load_dataset(conn)
    assert review_status(event, ds.event_reviews, ds.settings) == "approved"
    plan = plan_invitations(ds, event, check_guest_list(ds, event, imported, AS_OF), {}, NOW)
    upsert_invitations(conn, plan.created)
    assert len(plan.created) == 11 and [g.name for g in plan.waiting_for_approval] == ["Peter Lang"]
    assert "Peter Lang" not in {ds.guest(i.guest_id).name for i in plan.created}

    # the public office holder needs a justification of at least 20 characters and two approvals
    peter = by_name["Peter Lang"]
    with pytest.raises(ApprovalError):
        request_approval(peter.invitation_id, Light.RED, "x" * (MIN_RED_JUSTIFICATION - 1), "Anna Organiser", NOW)
    request = request_approval(peter.invitation_id, Light.RED, "Municipal council member and long-standing client",
                               "Anna Organiser", NOW, event_id=event.id, guest_id=peter.guest.id)
    append_request(conn, request)
    tom = decide(request, [], "Tom Teamlead", Role.TEAM_LEAD, Decision.APPROVED, NOW)
    append_decision(conn, tom)
    ds = load_dataset(conn)
    half = plan_invitations(ds, event, check_guest_list(ds, event, imported, AS_OF), {}, NOW)
    assert half.created == [] and [g.name for g in half.waiting_for_approval] == ["Peter Lang"]
    append_decision(conn, decide(request, [tom], "Cora Compliance", Role.COMPLIANCE, Decision.APPROVED, NOW))
    ds = load_dataset(conn)
    last = plan_invitations(ds, event, check_guest_list(ds, event, imported, AS_OF), {}, NOW)
    assert [ds.guest(i.guest_id).name for i in last.created] == ["Peter Lang"]
    conn.close()
