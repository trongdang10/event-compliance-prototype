import dataclasses
import datetime
from collections import Counter

import pytest

from eventcomp.approvals import decide, request_approval
from eventcomp.excel_io import GuestListImport, InvoiceData, MatchedRow
from eventcomp.fairness import Candidate
from eventcomp.lights import Action
from eventcomp.postevent import add_walk_in, apply_checkin
from eventcomp.models import (Basis, CostCategory, Dataset, Decision, EntryKind, Event, EventFormat, EventStatus, Guest,
                              Invitation, InvitationSource, InvitationStatus as St, Light, Organisation, EventPurpose, EventReview,
                              OrgType, Role, Tier)
from eventcomp.settings import default_settings
from eventcomp.lights import PUBLIC_OFFICE_REASON
from eventcomp.settings import BankLimit
from eventcomp.workflow import (BankWarning, HospitalityOverCap, GiftWarning, Pick, approval_text, check_guest_list, checked_rows, dashboard_summary, data_years, decided_by_text, hospitality_over_cap,
                                default_year, find_guests, moot_requests, post_event_choices, request_target,
                                find_invitation_target, guest_profile, invitation_id, invoice_by_guest,
                                light_counts, open_requests, actual_hospitality_per_attendee, compliance_queue, pending_requests, plan_invitations, plan_selection,
                                post_event_breaches, replacements, selection_candidates,
                                simulate_registrations)

S = default_settings()
JUSTIFICATION = "Board member of the host bank"  # red requests need at least 20 characters
AS_OF = datetime.date(2026, 11, 30)
NOW = datetime.datetime(2026, 11, 30, 10, 0)
HOST = Organisation("host", "Regionalbank Elbe-Nord eG", OrgType.BANK, "Hamburg", "Hamburg", "North")
EVENT = Event("demo-hannover", "Forum", datetime.date(2026, 12, 10), "Hannover", "North", "host", "digital",
              EventFormat.REGIONAL, 100, 6000.0, 40.0, 25.0)
PAST = Event("ev-old", "Old", datetime.date(2026, 5, 1), "Hamburg", "North", "host", "digital",
             EventFormat.REGIONAL, 3, 0.0, 0.0, 0.0, EventStatus.SETTLED, None, 0.0, 0.0)


def guest(id, tier=Tier.EMPLOYEE, name=None) -> Guest:
    return Guest(id, name or id, f"{id}@x.example", "host", tier, "North")


def spent(guest_id, amount) -> Invitation:
    """An attended invitation to the settled PAST event costing `amount` (as individual cost)."""
    return Invitation(f"inv-ev-old-{guest_id}", "ev-old", guest_id, St.ATTENDED,
                      actual_individual_eur=amount, was_registered=True)


def make_ds(guests, invitations=(), requests=(), decisions=(), settings=S) -> Dataset:
    return Dataset([HOST], list(guests), [PAST, EVENT], list(invitations), list(requests), list(decisions),
                   settings)


def approve_both(req, first="Tom Teamlead", second="Cora Compliance") -> list:
    """The Team Lead and Compliance decisions that approve `req`."""
    d1 = decide(req, [], first, Role.TEAM_LEAD, Decision.APPROVED, NOW)
    return [d1, decide(req, [d1], second, Role.COMPLIANCE, Decision.APPROVED, NOW)]


def imported(*guests, gift=True) -> GuestListImport:
    return GuestListImport([MatchedRow(n + 2, g, gift, 0.0) for n, g in enumerate(guests)], [], [])


# green: 150.71 of 200; orange: +60 -> 210.71 (1.054); red: +110 -> 260.71
GREEN, ORANGE, RED = guest("green"), guest("orange"), guest("red")
SPEND = [spent("orange", 60.0), spent("red", 110.0)]


def test_invitation_id_is_deterministic_and_resolvable():
    ds = make_ds([GREEN])
    assert invitation_id("demo-hannover", "green") == "inv-demo-hannover-green"
    assert find_invitation_target(ds, "inv-demo-hannover-green") == (EVENT, GREEN)
    assert find_invitation_target(ds, "inv-unknown-green") is None


def test_check_guest_list_computes_lights_counts_and_status():
    ds = make_ds([GREEN, ORANGE, RED], SPEND)
    checked = check_guest_list(ds, EVENT, imported(GREEN, ORANGE, RED), AS_OF)
    assert [c.result.light for c in checked] == [Light.GREEN, Light.ORANGE, Light.RED]
    assert [c.result.action for c in checked] == [Action.ALLOW, Action.NEEDS_APPROVAL, Action.NEEDS_JUSTIFIED_APPROVAL]
    assert checked[1].result.used_eur == 60.0
    assert checked[1].invitations_12m == 1 and checked[0].invitations_12m == 0
    assert [c.invitation_id for c in checked] == [f"inv-demo-hannover-{g}" for g in ("green", "orange", "red")]
    assert [c.already_invited for c in checked] == [False, False, False]
    assert [c.cleared for c in checked] == [True, False, False]
    assert light_counts(checked) == {Light.GREEN: 1, Light.YELLOW: 0, Light.ORANGE: 1, Light.RED: 1}


def test_gift_column_is_used_for_the_light():
    ds = make_ds([ORANGE], SPEND)
    (c,) = check_guest_list(ds, EVENT, imported(ORANGE, gift=False), AS_OF)
    assert c.result.this_event_eur == pytest.approx(6000 / 70 + 40)  # no gift: 185.71 -> YELLOW
    assert c.result.light == Light.YELLOW


def test_no_gift_applies_to_new_invitations_only():
    # ticking "No gift" must not change the numbers of a guest whose stored invitation has the gift
    invited = Invitation(invitation_id(EVENT.id, "orange"), EVENT.id, "orange", St.INVITED)
    ds = make_ds([ORANGE, GREEN], SPEND + [invited])
    old, new = check_guest_list(ds, EVENT, imported(ORANGE, GREEN), AS_OF, frozenset({"orange", "green"}))
    assert old.already_invited and old.receives_gift and old.result.this_event_eur == pytest.approx(6000 / 70 + 40 + 25)
    assert not new.already_invited and not new.receives_gift
    assert new.result.this_event_eur == pytest.approx(6000 / 70 + 40)


def test_a_stored_invitation_keeps_its_own_gift_and_travel_cost():
    # the planner ticked "No gift" and created the invitation: it is stored without the gift
    stored = Invitation(invitation_id(EVENT.id, "orange"), EVENT.id, "orange", St.INVITED, receives_gift=False,
                        planned_individual_eur=12.0)
    ds = make_ds([ORANGE], SPEND + [stored])
    expected = 6000 / 70 + 40 + 12.0  # no gift; the stored travel cost, not the list's 0.0
    for ticked in (frozenset(), frozenset({"orange"})):
        (c,) = check_guest_list(ds, EVENT, imported(ORANGE), AS_OF, ticked)
        assert c.already_invited and not c.receives_gift
        assert c.result.this_event_eur == pytest.approx(expected) and c.result.light == Light.YELLOW
        assert c.gift_warning is None
    with_gift = dataclasses.replace(stored, receives_gift=True)  # stored with the gift, the list says no gift
    (c,) = check_guest_list(make_ds([ORANGE], SPEND + [with_gift]), EVENT, imported(ORANGE, gift=False), AS_OF)
    assert c.receives_gift and c.result.this_event_eur == pytest.approx(expected + 25.0)


def test_approved_text_and_note_follow_the_role_order_not_the_decision_time():
    req = request_approval(invitation_id(EVENT.id, "orange"), Light.ORANGE, "Speaker", "Anna Organiser", NOW)
    cora = decide(req, [], "Cora Compliance", Role.COMPLIANCE, Decision.APPROVED, NOW)
    tom = decide(req, [cora], "Tom Teamlead", Role.TEAM_LEAD, Decision.APPROVED, NOW + datetime.timedelta(hours=1))
    ds = make_ds([ORANGE], SPEND, [req], [cora, tom])
    (c,) = check_guest_list(ds, EVENT, imported(ORANGE), AS_OF)
    assert approval_text(c) == "Approved by Team Lead (Tom Teamlead) and Compliance (Cora Compliance)"
    assert notes(ds, [c]) == [("orange", "Exception approved by Team Lead and Compliance · not invited yet")]
    invited = Invitation(invitation_id(EVENT.id, "orange"), EVENT.id, "orange", St.INVITED)
    ds = make_ds([ORANGE], SPEND + [invited], [req], [cora, tom])
    (c,) = check_guest_list(ds, EVENT, imported(ORANGE), AS_OF)
    assert notes(ds, [c]) == [("orange", "Invited · exception approved by Team Lead and Compliance")]


def test_hospitality_over_cap_is_decided_by_the_engine():
    held = dataclasses.replace(EVENT, status=EventStatus.HELD, fixed_costs_eur=1000.0, fixed_hospitality_eur=200.0,
                               per_head_variable_eur=38.0)
    invs = attendees(held, 20)
    assert hospitality_over_cap(held, invs, S) is None  # 48 per attendee, under the 60 cap
    tight = dataclasses.replace(S, hospitality_cap_per_person_eur=40.0)
    assert hospitality_over_cap(held, invs, tight) == HospitalityOverCap(held, 48.0, 40.0)
    assert hospitality_over_cap(held, invs, dataclasses.replace(S, hospitality_cap_per_person_eur=48.0)) is None
    assert hospitality_over_cap(held, [], tight) is None  # nobody attended


def test_decided_by_text_lists_every_decision_with_role_and_name():
    req = request_approval("inv-1", Light.ORANGE, "Speaker", "Anna", NOW)
    assert decided_by_text(approve_both(req)) == "Team Lead (Tom Teamlead); Compliance (Cora Compliance)"
    assert decided_by_text([]) == ""


def test_request_status_and_clearance_follow_the_approvals():
    inv_id = invitation_id(EVENT.id, "orange")
    req = request_approval(inv_id, Light.ORANGE, "Speaker", "Anna Organiser", NOW)
    ds = make_ds([ORANGE], SPEND, [req])
    (c,) = check_guest_list(ds, EVENT, imported(ORANGE), AS_OF)
    assert (c.request_status, c.cleared) == ("pending", False)
    first, second = approve_both(req)
    (c,) = check_guest_list(make_ds([ORANGE], SPEND, [req], [first]), EVENT, imported(ORANGE), AS_OF)
    assert (c.request_status, c.cleared) == ("pending", False)  # one of two approvals
    assert c.decisions == (first,)
    (c,) = check_guest_list(make_ds([ORANGE], SPEND, [req], [first, second]), EVENT, imported(ORANGE), AS_OF)
    assert (c.request_status, c.cleared) == ("approved", True)
    assert c.decisions == (first, second)


def test_replacements_are_distinct_same_tier_and_not_on_the_list():
    pool = [guest(f"free{n}", name=f"free{n}") for n in range(3)] + [guest("boss", Tier.BOARD)]
    red2 = guest("red2")
    ds = make_ds([GREEN, ORANGE, RED, red2] + pool, SPEND + [spent("red2", 110.0)])
    checked = check_guest_list(ds, EVENT, imported(GREEN, ORANGE, RED, red2), AS_OF)
    repl = replacements(ds, EVENT, checked, AS_OF)
    assert set(repl) == {"orange", "red", "red2"}  # only ORANGE/RED rows
    assert sorted(c.guest.id for c in repl.values()) == ["free0", "free1", "free2"]
    assert all(c.guest.tier == Tier.EMPLOYEE for c in repl.values())


def test_plan_creates_cleared_rows_and_holds_back_the_rest():
    ds = make_ds([GREEN, ORANGE, RED], SPEND)
    checked = check_guest_list(ds, EVENT, imported(GREEN, ORANGE, RED), AS_OF)
    plan = plan_invitations(ds, EVENT, checked, {}, NOW)
    (inv,) = plan.created
    assert (inv.id, inv.guest_id, inv.status, inv.source, inv.light_at_invite, inv.created_at) == (
        "inv-demo-hannover-green", "green", St.INVITED, InvitationSource.IMPORT, Light.GREEN, NOW)
    assert [g.id for g in plan.waiting_for_approval] == ["orange", "red"]
    assert plan.blocked == [] and plan.already_invited == []


def leisure_ds(*reviews, guests=(GREEN, ORANGE)):
    leisure = dataclasses.replace(EVENT, purpose=EventPurpose.LEISURE, created_by="Anna Organiser")
    ds = dataclasses.replace(make_ds(list(guests), SPEND), events=[PAST, leisure])
    return dataclasses.replace(ds, event_reviews=list(reviews)), leisure


def test_plan_invitations_waits_for_the_review():
    ds, leisure = leisure_ds()
    checked = check_guest_list(ds, leisure, imported(GREEN), AS_OF)
    plan = plan_invitations(ds, leisure, checked, {}, NOW)
    assert (plan.created, plan.already_invited, plan.waiting_for_approval, plan.blocked, plan.already_replaced) == (
        [], [], [], [], [])
    assert plan.review_status == "pending"
    rejected = EventReview("rev-1", leisure.id, "Cora Compliance", Role.COMPLIANCE, Decision.REJECTED, "no", NOW)
    ds, _ = leisure_ds(rejected)
    plan = plan_invitations(ds, leisure, checked, {}, NOW)
    assert plan.created == [] and plan.review_status == "rejected"
    approved = dataclasses.replace(rejected, id="rev-2", decision=Decision.APPROVED, decided_at=NOW + datetime.timedelta(hours=1))
    ds, _ = leisure_ds(rejected, approved)
    plan = plan_invitations(ds, leisure, checked, {}, NOW)
    assert [i.guest_id for i in plan.created] == ["green"] and plan.review_status == "approved"


def test_an_event_that_needs_no_review_plans_as_before():
    ds = make_ds([GREEN])
    plan = plan_invitations(ds, EVENT, check_guest_list(ds, EVENT, imported(GREEN), AS_OF), {}, NOW)
    assert [i.guest_id for i in plan.created] == ["green"] and plan.review_status == "not_needed"


def test_plan_selection_waits_for_the_review():
    ds, leisure = leisure_ds(guests=(guest("fair"),))
    rows = selection_candidates(ds, leisure, {Tier.EMPLOYEE: 1}, AS_OF)
    pick = [Pick("fair")]
    plan = plan_selection(ds, leisure, rows, pick, NOW)
    assert (plan.created, plan.needs_reason, plan.needs_approval, plan.blocked) == ([], [], [], [])
    assert plan.review_status == "pending"
    approved = EventReview("rev-1", leisure.id, "Cora Compliance", Role.COMPLIANCE, Decision.APPROVED, "ok", NOW)
    ds, _ = leisure_ds(approved, guests=(guest("fair"),))
    plan = plan_selection(ds, leisure, rows, pick, NOW)
    assert len(plan.created) == 1 and plan.review_status == "approved"


def test_plan_invites_an_approved_orange_guest():
    req = request_approval(invitation_id(EVENT.id, "orange"), Light.ORANGE, "Speaker", "Anna", NOW)
    ds = make_ds([ORANGE], SPEND, [req], approve_both(req))
    plan = plan_invitations(ds, EVENT, check_guest_list(ds, EVENT, imported(ORANGE), AS_OF), {}, NOW)
    assert [(i.guest_id, i.light_at_invite) for i in plan.created] == [("orange", Light.ORANGE)]


def test_plan_with_hard_block_never_invites_orange_or_red_even_if_approved():
    req = request_approval(invitation_id(EVENT.id, "orange"), Light.ORANGE, "Speaker", "Anna", NOW)
    ds = make_ds([ORANGE, RED], SPEND, [req], approve_both(req), dataclasses.replace(S, hard_block=True))
    plan = plan_invitations(ds, EVENT, check_guest_list(ds, EVENT, imported(ORANGE, RED), AS_OF), {}, NOW)
    assert plan.created == [] and [g.id for g in plan.blocked] == ["orange", "red"]


def test_plan_uses_the_replacement_instead_of_the_flagged_guest():
    free = guest("free")
    ds = make_ds([RED, free], SPEND)
    checked = check_guest_list(ds, EVENT, imported(RED), AS_OF)
    repl = replacements(ds, EVENT, checked, AS_OF)
    plan = plan_invitations(ds, EVENT, checked, {"red": repl["red"]}, NOW)
    (inv,) = plan.created
    assert (inv.guest_id, inv.source, inv.light_at_invite) == ("free", InvitationSource.SUGGESTION, Light.GREEN)
    assert inv.replaces_guest_id == "red"  # the link is stored, so the guest is never replaced twice
    assert plan.waiting_for_approval == []


def test_a_replaced_guest_is_not_replaced_again():
    # review 2026-12-01: a stale "Use replacement" tick invited a new replacement on every click
    first = Invitation(invitation_id(EVENT.id, "spare"), EVENT.id, "spare", St.INVITED,
                       source=InvitationSource.SUGGESTION, replaces_guest_id="red")
    other = guest("other", name="Olga Other")
    ds = make_ds([RED, SPARE, other], SPEND + [first])
    checked = check_guest_list(ds, EVENT, imported(RED), AS_OF)
    assert checked[0].replaced_by == SPARE
    assert replacements(ds, EVENT, checked, AS_OF) == {}
    plan = plan_invitations(ds, EVENT, checked, {"red": Candidate(other, 0, 0.0, 200.0, Light.GREEN)}, NOW)
    assert plan.created == [] and plan.waiting_for_approval == []
    assert [g.id for g in plan.already_replaced] == ["red"]


def test_plan_skips_guests_already_invited_to_the_event():
    existing = Invitation(invitation_id(EVENT.id, "green"), EVENT.id, "green", St.REGISTERED)
    ds = make_ds([GREEN], [existing])
    checked = check_guest_list(ds, EVENT, imported(GREEN), AS_OF)
    assert checked[0].already_invited is True
    plan = plan_invitations(ds, EVENT, checked, {}, NOW)
    assert plan.created == [] and [g.id for g in plan.already_invited] == ["green"]


def test_simulate_registrations_registers_invited_only():
    invs = [Invitation("a", "e", "g1", St.INVITED), Invitation("b", "e", "g2", St.DECLINED),
            Invitation("c", "e", "g3", St.REGISTERED)]
    changed = simulate_registrations(invs)
    assert [(i.id, i.status, i.was_registered) for i in changed] == [("a", St.REGISTERED, True)]


def test_simulated_registrations_leave_every_tenth_unconfirmed():
    invs = [Invitation(f"i{n:03d}", "e", f"g{n:03d}", St.INVITED) for n in reversed(range(100))]
    changed = simulate_registrations(invs)
    assert [i.guest_id for i in changed] == sorted(i.guest_id for i in changed)  # sorted by guest id
    assert Counter(i.policy_confirmed for i in changed) == {True: 90, None: 10}
    assert [i.guest_id for i in changed if i.policy_confirmed is None] == [f"g{n:03d}" for n in range(9, 100, 10)]


def test_pending_requests_for_a_role():
    orange = request_approval("inv-1", Light.ORANGE, "Speaker", "Anna", NOW)
    red = request_approval("inv-2", Light.RED, JUSTIFICATION, "Anna", NOW)
    done = request_approval("inv-3", Light.ORANGE, "Other", "Anna", NOW)
    dec = decide(done, [], "Tom", Role.TEAM_LEAD, Decision.REJECTED, NOW)
    half = request_approval("inv-4", Light.ORANGE, "Panel", "Anna", NOW)
    half_dec = decide(half, [], "Tina", Role.TEAM_LEAD, Decision.APPROVED, NOW)
    ds = make_ds([], [], [orange, red, done, half], [dec, half_dec])
    assert pending_requests(ds, Role.TEAM_LEAD) == [orange, red]   # both roles decide every request
    assert pending_requests(ds, Role.COMPLIANCE) == [orange, red, half]  # `half` only waits for Compliance
    assert pending_requests(ds, Role.ORGANISER) == []
    assert [r.id for r in open_requests(ds)] == [orange.id, red.id, half.id]  # each request once


# --- export for the host bank: the Note says what happened to each row -------------------------
YELLOW = guest("yellow")  # 20 + 150.71 = 170.71 of 200 (0.85)
SPARE = guest("spare", name="Sam Spare")


def notes(ds, checked, use_replacement=None) -> list[tuple[str, str]]:
    return [(r.name, r.note) for r in checked_rows(ds, EVENT, checked, use_replacement or {})]


def test_checked_rows_carry_guest_light_and_this_event_cost():
    ds = make_ds([GREEN], SPEND)
    (row,) = checked_rows(ds, EVENT, check_guest_list(ds, EVENT, imported(GREEN), AS_OF), {})
    assert (row.name, row.email, row.organisation, row.tier, row.light) == (
        "green", "green@x.example", "Regionalbank Elbe-Nord eG", "Employee / Advisor", Light.GREEN)
    assert row.this_event_eur == pytest.approx(6000 / 70 + 40 + 25)


def test_export_notes_before_anything_is_decided():
    ds = make_ds([GREEN, YELLOW, ORANGE, RED], SPEND + [spent("yellow", 20.0)])
    checked = check_guest_list(ds, EVENT, imported(GREEN, YELLOW, ORANGE, RED), AS_OF)
    assert notes(ds, checked) == [("green", "Can be invited"),
                                  ("yellow", "Can be invited (close to the limit)"),
                                  ("orange", "Not invited: needs Team Lead + Compliance approval"),
                                  ("red", "Not invited: needs Team Lead + Compliance approval")]


def test_export_notes_follow_invitations_and_approvals():
    orange2, orange3 = guest("orange2"), guest("orange3")
    req_ok = request_approval(invitation_id(EVENT.id, "orange"), Light.ORANGE, "Speaker", "Anna Organiser", NOW)
    req_open = request_approval(invitation_id(EVENT.id, "red"), Light.RED, JUSTIFICATION, "Anna Organiser", NOW)
    req_no = request_approval(invitation_id(EVENT.id, "orange2"), Light.ORANGE, "Regular", "Anna Organiser", NOW)
    req_later = request_approval(invitation_id(EVENT.id, "orange3"), Light.ORANGE, "Panel", "Anna Organiser", NOW)
    decisions = [*approve_both(req_ok),
                 decide(req_open, [], "Tom Teamlead", Role.TEAM_LEAD, Decision.APPROVED, NOW),  # Compliance still open
                 decide(req_no, [], "Tom Teamlead", Role.TEAM_LEAD, Decision.REJECTED, NOW),
                 *approve_both(req_later)]
    invs = SPEND + [spent("orange2", 60.0), spent("orange3", 60.0),
                    Invitation(invitation_id(EVENT.id, "green"), EVENT.id, "green", St.REGISTERED),
                    Invitation(invitation_id(EVENT.id, "orange"), EVENT.id, "orange", St.INVITED)]
    ds = make_ds([GREEN, ORANGE, RED, orange2, orange3], invs, [req_ok, req_open, req_no, req_later], decisions)
    checked = check_guest_list(ds, EVENT, imported(GREEN, ORANGE, RED, orange2, orange3), AS_OF)
    assert notes(ds, checked) == [("green", "Registered"),
                                  ("orange", "Invited · exception approved by Team Lead and Compliance"),
                                  ("red", "Waiting for Compliance approval"),
                                  ("orange2", "Not invited: exception rejected by Team Lead"),
                                  ("orange3", "Exception approved by Team Lead and Compliance · not invited yet")]


def test_export_note_under_hard_block():
    ds = make_ds([ORANGE], SPEND, settings=dataclasses.replace(S, hard_block=True))
    checked = check_guest_list(ds, EVENT, imported(ORANGE), AS_OF)
    assert notes(ds, checked) == [("orange", "Not invited: blocked (hard block)")]


def test_export_names_the_replacement_and_adds_it_as_a_row():
    ds = make_ds([RED, SPARE], SPEND)
    checked = check_guest_list(ds, EVENT, imported(RED), AS_OF)
    rows = checked_rows(ds, EVENT, checked, {"red": Candidate(SPARE, 0, 0.0, 200.0, Light.GREEN)})
    assert [(r.name, r.light, r.note) for r in rows] == [
        ("red", Light.RED, "Not invited: replaced by Sam Spare"),
        ("Sam Spare", Light.GREEN, "Replacement for red · not invited yet")]
    assert rows[1].this_event_eur == pytest.approx(6000 / 70 + 40 + 25)


def test_export_uses_the_stored_replacement_link():
    inv = Invitation(invitation_id(EVENT.id, "spare"), EVENT.id, "spare", St.INVITED,
                     source=InvitationSource.SUGGESTION, replaces_guest_id="red")
    ds = make_ds([RED, SPARE], SPEND + [inv])
    checked = check_guest_list(ds, EVENT, imported(RED), AS_OF)
    assert notes(ds, checked) == [("red", "Not invited: replaced by Sam Spare"),
                                  ("Sam Spare", "Replacement for red · Invited")]


def test_export_lists_a_replacement_invited_before_the_link_existed():
    inv = Invitation(invitation_id(EVENT.id, "spare"), EVENT.id, "spare", St.INVITED,
                     source=InvitationSource.SUGGESTION)
    ds = make_ds([RED, SPARE], SPEND + [inv])
    checked = check_guest_list(ds, EVENT, imported(RED), AS_OF)
    assert notes(ds, checked) == [("red", "Not invited: needs Team Lead + Compliance approval"),
                                  ("Sam Spare", "Added as replacement · Invited")]


def test_approval_text_counts_the_approvals():
    req = request_approval(invitation_id(EVENT.id, "orange"), Light.ORANGE, "Speaker", "Anna Organiser", NOW)
    (c,) = check_guest_list(make_ds([ORANGE], SPEND, [req]), EVENT, imported(ORANGE), AS_OF)
    assert approval_text(c) == ("Approval requested by Anna Organiser · 0 of 2 approvals · "
                                "waiting for Team Lead and Compliance")
    first, second = approve_both(req)
    (c,) = check_guest_list(make_ds([ORANGE], SPEND, [req], [first]), EVENT, imported(ORANGE), AS_OF)
    assert approval_text(c) == "Approval requested by Anna Organiser · 1 of 2 approvals · waiting for Compliance"
    (c,) = check_guest_list(make_ds([ORANGE], SPEND, [req], [first, second]), EVENT, imported(ORANGE), AS_OF)
    assert approval_text(c) == "Approved by Team Lead (Tom Teamlead) and Compliance (Cora Compliance)"
    dec = decide(req, [], "Tom Teamlead", Role.TEAM_LEAD, Decision.REJECTED, NOW)
    (c,) = check_guest_list(make_ds([ORANGE], SPEND, [req], [dec]), EVENT, imported(ORANGE), AS_OF)
    assert approval_text(c) == "Rejected by Team Lead (Tom Teamlead)"
    late = decide(req, [first], "Cora Compliance", Role.COMPLIANCE, Decision.REJECTED, NOW)
    (c,) = check_guest_list(make_ds([ORANGE], SPEND, [req], [first, late]), EVENT, imported(ORANGE), AS_OF)
    assert approval_text(c) == "Rejected by Compliance (Cora Compliance)"
    (c,) = check_guest_list(make_ds([ORANGE], SPEND), EVENT, imported(ORANGE), AS_OF)
    assert approval_text(c) is None


# --- Task 13: post-event, guest selection, guest profile ---------------------------------------
def test_post_event_breaches_name_the_cause():
    r1, r2, d, w = guest("r1"), guest("r2"), guest("d"), guest("w")
    invs = [Invitation(invitation_id(EVENT.id, g.id), EVENT.id, g.id, St.REGISTERED) for g in (r1, r2, d)]
    invs[2] = dataclasses.replace(invs[2], status=St.DECLINED)  # registered, then declined
    result = apply_checkin(EVENT, invs, {"r1", "d", "w"})
    walk_in = add_walk_in(result.event, "w", NOW)
    ds = dataclasses.replace(make_ds([r1, r2, d, w], result.invitations + [walk_in]),
                             events=[PAST, result.event])
    rows = post_event_breaches(ds, result.event, set(result.declined_but_attended))
    assert {row.guest.id: row.cause for row in rows} == {
        "r1": "low attendance", "d": "declined but attended", "w": "attended without registration"}
    by_id = {row.guest.id: row.breach for row in rows}
    assert by_id["r1"].used_before == pytest.approx(6000 / 70 + 40 + 25)  # the reservation before the event
    assert by_id["d"].used_before == 0.0 and by_id["w"].used_before == 0.0
    assert by_id["r1"].used_after == pytest.approx(6000 / 3 + 40 + 25)    # three attendees share the costs
    assert by_id["r1"].light_after == Light.RED


def test_invoice_individual_costs_are_matched_by_email():
    inv = InvoiceData(5800.0, 38.0, {"green@x.example": 120.0, "nobody@x.example": 5.0})
    assert invoice_by_guest(inv, [GREEN]) == ({"green": 120.0}, ["nobody@x.example"])
    assert invoice_by_guest(InvoiceData(5800.0, 38.0, None), [GREEN]) == (None, [])


def test_selection_marks_the_fair_top_n_and_lists_more():
    busy, idle_, mid = guest("busy"), guest("idle"), guest("mid")
    past = [spent(g, 0.0) for g in ("busy", "mid")] + [
        Invitation("inv-x-busy", "ev-old2", "busy", St.ATTENDED, was_registered=True)]
    old2 = dataclasses.replace(PAST, id="ev-old2", date=datetime.date(2026, 6, 1))
    ds = dataclasses.replace(make_ds([busy, idle_, mid], past), events=[PAST, old2, EVENT])
    rows = selection_candidates(ds, EVENT, {Tier.EMPLOYEE: 1}, AS_OF)
    assert [(r.candidate.guest.id, r.fair) for r in rows] == [("idle", True), ("mid", False), ("busy", False)]
    assert rows[0].this_event_eur == pytest.approx(6000 / 70 + 40 + 25)


def selection_ds():
    fair, other = guest("fair"), guest("other")
    ds = make_ds([fair, other, ORANGE], SPEND + [spent("other", 0.0)])
    return ds, selection_candidates(ds, EVENT, {Tier.EMPLOYEE: 1}, AS_OF)


def test_selection_outside_the_fair_top_n_needs_a_strategic_reason():
    ds, rows = selection_ds()
    plan = plan_selection(ds, EVENT, rows, [Pick("fair"), Pick("other", strategic=True, reason="  ")], NOW)
    assert plan.created == [] and [g.id for g in plan.needs_reason] == ["other"]
    plan = plan_selection(ds, EVENT, rows, [Pick("fair"), Pick("other", strategic=True, reason="Speaker")], NOW)
    assert [(i.guest_id, i.strategic, i.strategic_reason, i.source) for i in plan.created] == [
        ("fair", False, "", InvitationSource.SUGGESTION), ("other", True, "Speaker", InvitationSource.SUGGESTION)]
    assert all(i.status == St.INVITED and i.light_at_invite == Light.GREEN for i in plan.created)


def test_selection_does_not_invite_orange_or_red_without_an_approval():
    ds, rows = selection_ds()
    plan = plan_selection(ds, EVENT, rows, [Pick("orange", strategic=True, reason="Board wish")], NOW)
    assert plan.created == [] and [g.id for g in plan.needs_approval] == ["orange"]


def test_guest_profile_totals_and_pending_reference():
    invited = Invitation(invitation_id(EVENT.id, "orange"), EVENT.id, "orange", St.INVITED)
    req = request_approval(invited.id, Light.ORANGE, "Speaker", "Anna Organiser", NOW)
    ds = make_ds([ORANGE, GREEN], SPEND + [invited], [req])
    p = guest_profile(ds, "orange", 2026)
    assert (p.limit_eur, p.used_eur) == (200.0, 60.0)
    assert sum(e.amount_eur for e, _ in p.entries) == p.used_eur
    # the settled PAST event has no fixed, variable or gift cost: share and gift entries are 0.0
    assert [(ev.id, e.kind.value, e.amount_eur) for e, ev in p.entries] == [
        ("ev-old", "gift", 0.0), ("ev-old", "individual", 60.0), ("ev-old", "share", 0.0)]
    assert p.pending_eur == pytest.approx(6000 / 70 + 40 + 25)
    assert p.if_all_accepted_eur == pytest.approx(60 + 6000 / 70 + 40 + 25)
    assert [(r.id, d, ev.id) for r, d, ev in p.requests] == [(req.id, (), EVENT.id)]


def test_find_guests_by_name_or_email_ignores_case():
    ds = make_ds([GREEN, ORANGE, guest("anna", name="Anna Schmidt")])
    assert [g.id for g in find_guests(ds, "SCHMIDT")] == ["anna"]
    assert [g.id for g in find_guests(ds, "orange@X.example")] == ["orange"]
    assert find_guests(ds, "  ") == []



# --- Task 14: dashboard tiles ------------------------------------------------------------------
def test_dashboard_summary_counts_lights_breaches_approvals_and_strategic_picks():
    a, b, c, d = guest("a"), guest("b"), guest("c"), guest("d")
    invs = [spent("a", 170.0), spent("b", 210.0),
            dataclasses.replace(spent("c", 300.0), light_at_invite=Light.GREEN),  # green when invited, red now
            spent("d", 100.0),
            # d: a reservation alone does not make a retroactive breach, but counts for the light
            Invitation(invitation_id(EVENT.id, "d"), EVENT.id, "d", St.REGISTERED, light_at_invite=Light.GREEN,
                       strategic=True, strategic_reason="Speaker")]
    open_req = request_approval("inv-1", Light.ORANGE, "Speaker", "Anna", NOW)
    done = request_approval("inv-2", Light.RED, JUSTIFICATION, "Anna", NOW)
    summary = dashboard_summary(make_ds([GREEN, a, b, c, d], invs, [open_req, done], approve_both(done)), 2026)
    assert summary.lights == {Light.GREEN: 1, Light.YELLOW: 1, Light.ORANGE: 1, Light.RED: 2}
    assert summary.retroactive_breaches == 1  # c only
    assert (summary.pending_approvals, summary.strategic_picks) == (1, 1)



# --- review 2026-12-01 ---------------------------------------------------------------------------
def test_an_approval_for_orange_does_not_cover_a_guest_who_is_now_red():
    req = request_approval(invitation_id(EVENT.id, "red"), Light.ORANGE, "Speaker", "Anna Organiser", NOW)
    ds = make_ds([RED], SPEND, [req], approve_both(req))
    (c,) = check_guest_list(ds, EVENT, imported(RED), AS_OF)
    assert (c.request_status, c.cleared, c.result.light) == ("approved", False, Light.RED)
    assert approval_text(c) == ("Approved as orange, but the guest is now red: a new request with a written "
                                "justification is needed")
    assert notes(ds, [c]) == [("red", "Not invited: now red, needs Team Lead + Compliance approval")]


def test_replacements_are_never_orange_or_red():
    # an over-limit replacement could never be invited: the request button belongs to the listed guest
    near, calm = guest("near", name="Nora Near"), guest("calm", name="Carl Calm")
    old2 = dataclasses.replace(PAST, id="ev-old2", date=datetime.date(2026, 6, 1))
    invs = SPEND + [spent("near", 60.0), spent("calm", 0.0),
                    Invitation("inv-x-calm", "ev-old2", "calm", St.ATTENDED, was_registered=True)]
    ds = dataclasses.replace(make_ds([RED, near, calm], invs), events=[PAST, old2, EVENT])
    checked = check_guest_list(ds, EVENT, imported(RED), AS_OF)
    assert replacements(ds, EVENT, checked, AS_OF)["red"].guest.id == "calm"  # Nora has fewer invitations but is orange
    only_near = make_ds([RED, near], SPEND + [spent("near", 60.0)])
    assert replacements(only_near, EVENT, check_guest_list(only_near, EVENT, imported(RED), AS_OF), AS_OF) == {}


def test_post_event_lists_events_of_the_last_twelve_months():
    # a December event invoiced in January must still accept walk-ins (R4: "also after the invoice")
    dec = dataclasses.replace(PAST, id="dec", date=datetime.date(2026, 12, 15))
    year_old = dataclasses.replace(PAST, id="old", date=datetime.date(2025, 12, 15))
    held = dataclasses.replace(PAST, id="held", status=EventStatus.HELD, date=datetime.date(2024, 1, 1))
    ds = dataclasses.replace(make_ds([GREEN]), events=[dec, year_old, held, EVENT])
    assert {e.id for e in post_event_choices(ds, datetime.date(2027, 1, 10))} == {"dec", "held", EVENT.id}


def test_dashboard_opens_on_the_latest_year_with_data():
    old = dataclasses.replace(PAST, id="old", date=datetime.date(2025, 3, 1))
    ds = dataclasses.replace(make_ds([GREEN]), events=[old, PAST, EVENT])
    assert data_years(ds) == [2026, 2025]
    assert default_year(ds, datetime.date(2026, 12, 1)) == 2026
    assert default_year(ds, datetime.date(2027, 1, 15)) == 2026  # a demo in 2027 does not open on empty tiles
    assert default_year(ds, datetime.date(2024, 6, 1)) == 2026



# --- review minors 11, 14, 15, 16 ------------------------------------------------------------------
def test_retroactive_breach_tile_ignores_knowingly_approved_exceptions():
    # green at one event and approved as orange at another, now orange: accepted, not retroactive;
    # approved as orange, now red: worse than accepted, so it counts
    known, worse = guest("known"), guest("worse")
    two = dataclasses.replace(PAST, id="ev-two", date=datetime.date(2026, 7, 1))
    def approved_orange(gid, amount):
        return Invitation(f"inv-ev-two-{gid}", "ev-two", gid, St.ATTENDED, actual_individual_eur=amount,
                          was_registered=True, light_at_invite=Light.ORANGE)
    invs = [dataclasses.replace(spent("known", 100.0), light_at_invite=Light.GREEN), approved_orange("known", 110.0),
            dataclasses.replace(spent("worse", 150.0), light_at_invite=Light.GREEN), approved_orange("worse", 150.0)]
    ds = dataclasses.replace(make_ds([known, worse], invs), events=[PAST, two, EVENT])
    assert dashboard_summary(ds, 2026).retroactive_breaches == 1


def test_declined_but_attended_cause_survives_a_reload():
    d = guest("d")
    declined = Invitation(invitation_id(EVENT.id, "d"), EVENT.id, "d", St.DECLINED, was_registered=True)
    result = apply_checkin(EVENT, [declined], {"d"})
    ds = dataclasses.replace(make_ds([d], result.invitations), events=[PAST, result.event])
    (row,) = post_event_breaches(ds, result.event)  # no session memory of the import
    assert row.cause == "declined but attended"


def test_requests_for_replaced_guests_or_past_events_are_no_longer_pending():
    replaced = request_approval(invitation_id(EVENT.id, "red"), Light.RED, JUSTIFICATION, "Anna", NOW)
    past = request_approval(invitation_id(PAST.id, "orange"), Light.ORANGE, "Late", "Anna", NOW)
    open_ = request_approval(invitation_id(EVENT.id, "orange"), Light.ORANGE, "Speaker", "Anna", NOW)
    repl = Invitation(invitation_id(EVENT.id, "spare"), EVENT.id, "spare", St.INVITED,
                      source=InvitationSource.SUGGESTION, replaces_guest_id="red")
    ds = make_ds([RED, ORANGE, SPARE], SPEND + [repl], [replaced, past, open_])
    assert pending_requests(ds, Role.TEAM_LEAD) == [open_] and pending_requests(ds, Role.COMPLIANCE) == [open_]
    assert {r.id: why for r, why in moot_requests(ds)} == {
        replaced.id: "the guest was replaced", past.id: "the event is no longer planned"}
    assert dashboard_summary(ds, 2026).pending_approvals == 1


def test_selection_lists_hard_blocked_picks_as_blocked():
    ds, _ = selection_ds()
    ds = dataclasses.replace(ds, settings=dataclasses.replace(S, hard_block=True))
    rows = selection_candidates(ds, EVENT, {Tier.EMPLOYEE: 1}, AS_OF)
    plan = plan_selection(ds, EVENT, rows, [Pick("orange", strategic=True, reason="Board wish")], NOW)
    assert plan.created == [] and plan.needs_approval == [] and [g.id for g in plan.blocked] == ["orange"]



# --- reviewer recommendation: requests carry their event and guest ---------------------------------
def test_request_target_uses_the_stored_event_and_guest():
    req = request_approval("not-the-usual-id", Light.ORANGE, "Speaker", "Anna", NOW, event_id=EVENT.id, guest_id="orange")
    ds = make_ds([ORANGE], SPEND, [req])
    assert request_target(ds, req) == (EVENT, ORANGE)
    assert [r.id for r, _, ev in guest_profile(ds, "orange", 2026).requests] == [req.id]


def test_request_target_falls_back_to_the_invitation_id_for_old_records():
    req = request_approval(invitation_id(EVENT.id, "orange"), Light.ORANGE, "Speaker", "Anna", NOW)
    assert request_target(make_ds([ORANGE], SPEND, [req]), req) == (EVENT, ORANGE)


def test_check_guest_list_finds_requests_by_event_and_guest():
    req = request_approval("not-the-usual-id", Light.ORANGE, "Speaker", "Anna", NOW, event_id=EVENT.id, guest_id="orange")
    (c,) = check_guest_list(make_ds([ORANGE], SPEND, [req], approve_both(req)), EVENT, imported(ORANGE), AS_OF)
    assert (c.request_status, c.cleared) == ("approved", True)


# --- gift counter, bank warning, public office (R9, R13, R14) ---------------------------------------
def two_events(prior_date=datetime.date(2026, 3, 1), limit=150.0):
    """g1 (Team Lead of bank-1) used 50 EUR (20 + gift 30) at e-prior; e-now costs 125 EUR (100 + gift 25)."""
    org = Organisation("bank-1", "Regionalbank Testfeld eG", OrgType.BANK, "Hamburg", "Hamburg", "North")
    g1 = Guest("g1", "G One", "g1@x.example", "bank-1", Tier.TEAM_LEAD, "North")
    prior = Event("e-prior", "Prior", prior_date, "Hamburg", "North", "bank-1", "digital", EventFormat.REGIONAL,
                  10, 0.0, 20.0, 30.0, EventStatus.SETTLED, None, 0.0, 20.0)
    now = Event("e-now", "Now", datetime.date(2026, 12, 10), "Hamburg", "North", "bank-1", "digital",
                EventFormat.REGIONAL, 10, 0.0, 100.0, 25.0)
    attended = Invitation("inv-e-prior-g1", "e-prior", "g1", St.ATTENDED, was_registered=True)
    settings = dataclasses.replace(S, bank_limits=(BankLimit("bank-1", Tier.TEAM_LEAD, limit),))
    return Dataset([org], [g1], [prior, now], [attended], [], [], settings), now, g1


def test_gift_warning_when_gifts_pass_the_threshold():  # 30 + 25 = 55 > 50
    ds, now, g1 = two_events()
    (c,) = check_guest_list(ds, now, imported(g1), AS_OF)
    assert c.gift_warning == GiftWarning(55.0, 50.0) and c.result.light == Light.GREEN
    assert c.receives_gift is True


def test_gift_warning_text():
    assert GiftWarning(55.0, 50.0).text == ("Gift > €50.00/year: tax deduction lost for all gifts to this person "
                                            "(gifts this year: €55.00)")


def test_no_gift_warning_at_exactly_the_threshold():  # 25 + 25 = 50
    ds, now, g1 = two_events()
    ds = dataclasses.replace(ds, events=[dataclasses.replace(e, gift_value_eur=25.0) if e.id == "e-prior" else e
                                         for e in ds.events])
    (c,) = check_guest_list(ds, now, imported(g1), AS_OF)
    assert c.gift_warning is None


def test_no_gift_option_removes_the_gift_and_the_warning():
    ds, now, g1 = two_events()
    (c,) = check_guest_list(ds, now, imported(g1), AS_OF, no_gift=frozenset({"g1"}))
    assert c.result.this_event_eur == pytest.approx(100.0) and c.gift_warning is None
    assert c.receives_gift is False


def test_a_guest_listed_without_a_gift_is_not_warned_when_earlier_gifts_are_small():
    ds, now, g1 = two_events()
    (c,) = check_guest_list(ds, now, imported(g1, gift=False), AS_OF)
    assert c.gift_warning is None and c.receives_gift is False  # 30 alone is under 50


def test_bank_warning_does_not_change_the_light():  # Team Lead used 50 + 125 = 175 > 150; company limit 300
    ds, now, g1 = two_events()
    (c,) = check_guest_list(ds, now, imported(g1), AS_OF)
    assert c.bank_warning == BankWarning("Regionalbank Testfeld eG", 150.0, 175.0)
    assert c.result.light == Light.GREEN and c.result.action == Action.ALLOW
    assert c.bank_warning.text == ("Over the acceptance limit of Regionalbank Testfeld eG: €175.00 of €150.00 "
                                   "(Muster Invest share only)")


def test_no_bank_warning_at_exactly_the_limit_or_without_a_limit():
    ds, now, g1 = two_events(limit=175.0)
    assert check_guest_list(ds, now, imported(g1), AS_OF)[0].bank_warning is None
    ds, now, g1 = two_events()
    ds = dataclasses.replace(ds, settings=S)
    assert check_guest_list(ds, now, imported(g1), AS_OF)[0].bank_warning is None


def test_removing_the_gift_can_clear_the_bank_warning():  # 50 + 100 = 150, not above 150
    ds, now, g1 = two_events()
    (c,) = check_guest_list(ds, now, imported(g1), AS_OF, no_gift=frozenset({"g1"}))
    assert c.bank_warning is None


def test_december_event_checked_in_january_uses_the_event_year():
    january = datetime.date(2027, 1, 5)
    ds, now, g1 = two_events()  # prior gift in 2026, same year as the December event
    assert check_guest_list(ds, now, imported(g1), january)[0].gift_warning == GiftWarning(55.0, 50.0)
    ds, now, g1 = two_events(prior_date=datetime.date(2027, 3, 1))  # prior gift in 2027: another year
    (c,) = check_guest_list(ds, now, imported(g1), january)
    assert c.gift_warning is None and c.bank_warning is None


def test_public_office_guest_is_red_in_the_check():
    ds, now, g1 = two_events()
    official = dataclasses.replace(g1, holds_public_office=True)
    ds = dataclasses.replace(ds, guests=[official])
    (c,) = check_guest_list(ds, now, imported(official), AS_OF)
    assert (c.result.light, c.result.forced_reason, c.cleared) == (Light.RED, PUBLIC_OFFICE_REASON, False)


def test_plan_invitations_respects_no_gift():
    ds, now, g1 = two_events()
    # hospitality of 100 per head is over the cap: Compliance has reviewed the event
    ds = dataclasses.replace(ds, event_reviews=[
        EventReview("rev-1", now.id, "Cora Compliance", Role.COMPLIANCE, Decision.APPROVED, "ok", NOW)])
    checked = check_guest_list(ds, now, imported(g1), AS_OF, no_gift=frozenset({"g1"}))
    plan = plan_invitations(ds, now, checked, {}, NOW)
    assert [(i.guest_id, i.receives_gift) for i in plan.created] == [("g1", False)]


def test_checked_rows_note_mentions_the_bank_limit_without_amounts():
    ds, now, g1 = two_events()
    checked = check_guest_list(ds, now, imported(g1), AS_OF)
    (row,) = checked_rows(ds, now, checked, {})
    assert row.note == "Can be invited · Over your bank's acceptance limit (Muster Invest share only)"
    clean = check_guest_list(ds, now, imported(g1), AS_OF, no_gift=frozenset({"g1"}))
    assert checked_rows(ds, now, clean, {})[0].note == "Can be invited"


# --- Guest Profile breakdown -------------------------------------------------------------------------
def profile_ds():
    """g1 attended e-prior (share 20, gift 30, travel 15) and is registered for e-now (share 100, gift 25)."""
    ds, now, g1 = two_events()
    invs = [dataclasses.replace(ds.invitations[0], actual_individual_eur=15.0),
            Invitation("inv-e-now-g1", "e-now", "g1", St.REGISTERED, was_registered=True)]
    return dataclasses.replace(ds, invitations=invs)


def test_profile_breakdown_sums_to_used_budget():
    p = guest_profile(profile_ds(), "g1", 2026)
    assert p.used_eur == pytest.approx(190.0)
    total = sum(sum(r.by_category.values()) + r.gift_eur + r.individual_eur for r in p.breakdown)
    assert total == pytest.approx(p.used_eur)


def test_profile_breakdown_rows_per_event_with_categories_and_gifts():
    p = guest_profile(profile_ds(), "g1", 2026)
    V, H, S_ = CostCategory.VENUE_CONTENT, CostCategory.HOSPITALITY, CostCategory.SIDE_PROGRAM
    assert [(r.event.id, r.basis) for r in p.breakdown] == [("e-prior", Basis.SETTLED), ("e-now", Basis.RESERVED)]
    prior, now = p.breakdown
    assert prior.by_category == {V: 0.0, H: 20.0, S_: 0.0} and (prior.gift_eur, prior.individual_eur) == (30.0, 15.0)
    assert now.by_category == {V: 0.0, H: 100.0, S_: 0.0} and (now.gift_eur, now.individual_eur) == (25.0, 0.0)
    assert p.gift_total_eur == 55.0
    assert p.bank_limit == BankLimit("bank-1", Tier.TEAM_LEAD, 150.0)


def test_profile_breakdown_shows_all_categories_even_when_not_counted():
    ds = profile_ds()
    ds = dataclasses.replace(ds, settings=dataclasses.replace(ds.settings, counted_categories=(CostCategory.SIDE_PROGRAM,)))
    p = guest_profile(ds, "g1", 2026)
    assert p.breakdown[0].by_category[CostCategory.HOSPITALITY] == 20.0  # shown, though it no longer counts
    assert p.used_eur == pytest.approx(30 + 15 + 25)                      # side program is 0, so only gift and travel


def test_profile_without_a_bank_limit_or_entries():
    ds = make_ds([GREEN])
    p = guest_profile(ds, "green", 2026)
    assert (p.bank_limit, p.breakdown, p.gift_total_eur) == (None, [], 0.0)


def test_earlier_gifts_over_the_threshold_still_warn_when_this_event_has_no_gift():
    ds, now, g1 = two_events()
    ds = dataclasses.replace(ds, events=[dataclasses.replace(e, gift_value_eur=60.0) if e.id == "e-prior" else e
                                         for e in ds.events])
    (c,) = check_guest_list(ds, now, imported(g1), AS_OF, no_gift=frozenset({"g1"}))
    assert c.gift_warning == GiftWarning(60.0, 50.0) and c.receives_gift is False
    (listed_no,) = check_guest_list(ds, now, imported(g1, gift=False), AS_OF)
    assert listed_no.gift_warning == GiftWarning(60.0, 50.0)


# --- Compliance queue and dashboard tiles (R15) -----------------------------------------------------
def attendees(event, n, status=St.ATTENDED):
    return [Invitation(f"i-{event.id}-{k}", event.id, f"a{k}", status, was_registered=True) for k in range(n)]


def test_actual_hospitality_per_attendee():
    held = dataclasses.replace(EVENT, status=EventStatus.HELD, fixed_costs_eur=1000.0, fixed_hospitality_eur=200.0,
                               per_head_variable_eur=38.0)
    invs = attendees(held, 20) + attendees(held, 5, St.NO_SHOW)  # no-shows do not share the costs
    assert actual_hospitality_per_attendee(held, invs) == 48.0  # 200 / 20 + 38
    settled = dataclasses.replace(held, status=EventStatus.SETTLED, actual_fixed_costs_eur=1000.0,
                                  actual_fixed_hospitality_eur=400.0, actual_per_head_variable_eur=30.0)
    assert actual_hospitality_per_attendee(settled, invs) == 50.0  # the invoice: 400 / 20 + 30
    assert actual_hospitality_per_attendee(held, attendees(held, 3, St.NO_SHOW)) is None  # nobody attended
    assert actual_hospitality_per_attendee(EVENT, attendees(EVENT, 3)) is None  # not held yet


def test_compliance_queue_collects_red_requests_reviews_breaches_and_hospitality():
    r1, r2, d, w = guest("r1"), guest("r2"), guest("d"), guest("w")
    held = dataclasses.replace(EVENT, fixed_hospitality_eur=300.0)  # 300 / 3 + 40 = 140 per attendee
    invs = [Invitation(invitation_id(held.id, g.id), held.id, g.id, St.REGISTERED) for g in (r1, r2, d)]
    invs[2] = dataclasses.replace(invs[2], status=St.DECLINED)
    result = apply_checkin(held, invs, {"r1", "d", "w"})
    walk_in = add_walk_in(result.event, "w", NOW)
    leisure = dataclasses.replace(EVENT, id="ev-leisure", title="Golf", purpose=EventPurpose.LEISURE)
    reviewed = dataclasses.replace(leisure, id="ev-reviewed", title="Golf 2")
    last_year = dataclasses.replace(result.event, id="ev-2025", date=datetime.date(2025, 6, 1))
    old_invs = [dataclasses.replace(i, id=f"old-{i.id}", event_id="ev-2025") for i in result.invitations + [walk_in]]
    red_open = request_approval("inv-red", Light.RED, JUSTIFICATION, "Anna", NOW)
    red_done = request_approval("inv-done", Light.RED, JUSTIFICATION, "Anna", NOW)
    orange_open = request_approval("inv-orange", Light.ORANGE, "Speaker", "Anna", NOW)
    approval = EventReview("rev-1", reviewed.id, "Cora Compliance", Role.COMPLIANCE, Decision.APPROVED, "ok", NOW)
    ds = Dataset([HOST], [r1, r2, d, w], [PAST, result.event, leisure, reviewed, last_year],
                 result.invitations + [walk_in] + old_invs, [red_open, red_done, orange_open],
                 approve_both(red_done), S, [approval])
    queue = compliance_queue(ds, 2026)
    assert [r.id for r in queue.red_requests] == [red_open.id]
    assert [e.id for e in queue.event_reviews] == ["ev-leisure"]
    assert {row.guest.id: row.cause for row in queue.breaches} == {
        "r1": "low attendance", "d": "declined but attended", "w": "attended without registration"}
    assert queue.hospitality_over_cap == [HospitalityOverCap(result.event, pytest.approx(140.0), 60.0)]
    assert {row.breach.event_id for row in queue.breaches} == {held.id}  # only events of the year
    assert queue.breaches == post_event_breaches(ds, result.event)  # the shared ledger changes nothing
    last = compliance_queue(ds, 2025)
    assert {row.breach.event_id for row in last.breaches} == {"ev-2025"}
    assert [h.event.id for h in last.hospitality_over_cap] == ["ev-2025"] and last.event_reviews == queue.event_reviews


def test_the_queue_is_empty_when_nothing_needs_compliance():
    ds = make_ds([GREEN])
    queue = compliance_queue(ds, 2026)
    assert (queue.red_requests, queue.event_reviews, queue.breaches, queue.hospitality_over_cap) == ([], [], [], [])
    assert dashboard_summary(ds, 2026).compliance_queue_items == 0


def test_dashboard_counts_gift_crossings_and_pending_reviews():
    a, b, c = guest("a"), guest("b"), guest("c")
    gifts = [dataclasses.replace(PAST, id="ev-g1", gift_value_eur=30.0), dataclasses.replace(PAST, id="ev-g2", gift_value_eur=30.0),
             dataclasses.replace(PAST, id="ev-g3", gift_value_eur=50.0)]
    invs = [Invitation(f"inv-{e.id}-{g}", e.id, g, St.ATTENDED, was_registered=True)
            for e, g in ((gifts[0], "a"), (gifts[1], "a"),   # a: 60 over the 50 threshold
                         (gifts[2], "b"),                    # b: exactly 50, not over
                         (gifts[0], "c"))]                   # c: 30
    leisure = dataclasses.replace(EVENT, id="ev-leisure", purpose=EventPurpose.LEISURE)
    ds = Dataset([HOST], [a, b, c], [PAST, *gifts, leisure], invs, [], [], S, [])
    summary = dashboard_summary(ds, 2026)
    assert summary.gift_threshold_crossings == 1
    assert (summary.event_reviews_pending, summary.compliance_queue_items) == (1, 1)
    approval = EventReview("rev-1", leisure.id, "Cora Compliance", Role.COMPLIANCE, Decision.APPROVED, "ok", NOW)
    summary = dashboard_summary(dataclasses.replace(ds, event_reviews=[approval]), 2026)
    assert (summary.event_reviews_pending, summary.compliance_queue_items) == (0, 0)
    assert dashboard_summary(ds, 2025).gift_threshold_crossings == 0  # gifts of another year do not count
    raised = dataclasses.replace(S, gift_tax_threshold_eur=25.0)
    assert dashboard_summary(dataclasses.replace(ds, settings=raised), 2026).gift_threshold_crossings == 3
