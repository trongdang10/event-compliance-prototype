import dataclasses
import datetime

import pytest

from eventcomp.ledger import build_ledger
from eventcomp.models import (CostCategory, Basis, EntryKind, Event, EventFormat, EventStatus, Guest, Invitation,
                              InvitationSource, InvitationStatus as St, Light, Tier)
from eventcomp.postevent import (Breach, add_walk_in, apply_checkin, apply_invoice,
                                 retroactive_breaches)
from eventcomp.settings import default_settings

S = default_settings()


def ev(**kw) -> Event:
    base = dict(id="e1", title="Forum", date=datetime.date(2026, 12, 10), city="Hannover",
                macro_region="North", host_organisation_id="o1", topic="digital",
                format=EventFormat.REGIONAL, planned_invites=100, fixed_costs_eur=6000.0,
                per_head_variable_eur=40.0, gift_value_eur=25.0)
    base.update(kw)
    return Event(**base)


def guest(n) -> Guest:
    return Guest(f"g{n}", f"Guest {n}", f"g{n}@x.de", "o1", Tier.EMPLOYEE, "North")


def inv(n, status=St.REGISTERED, **kw) -> Invitation:
    return Invitation(f"i{n}", "e1", f"g{n}", status, **kw)


def hundred():
    return [inv(n) for n in range(100)], [guest(n) for n in range(100)]


def test_checkin_marks_attended_and_no_show_and_moves_to_held():
    invs = [inv(1), inv(2), inv(3, St.DECLINED), inv(4, St.INVITED)]
    r = apply_checkin(ev(), invs, {"g1", "g4"})
    assert r.event.status == EventStatus.HELD
    assert {i.guest_id: i.status for i in r.invitations} == {
        "g1": St.ATTENDED, "g2": St.NO_SHOW, "g3": St.DECLINED, "g4": St.ATTENDED}
    assert r.not_invited_guest_ids == []


def test_checkin_reports_unknown_attendees():
    r = apply_checkin(ev(), [inv(1)], {"g1", "stranger2", "stranger1"})
    assert r.not_invited_guest_ids == ["stranger1", "stranger2"]
    assert [i.guest_id for i in r.invitations] == ["g1"]  # no invitation is invented


def test_checkin_twice_is_idempotent():
    invs, _ = hundred()
    ids = {f"g{n}" for n in range(20)}
    r1 = apply_checkin(ev(), invs, ids)
    r2 = apply_checkin(r1.event, r1.invitations, ids)
    assert r1 == r2


def test_checkin_twice_does_not_charge_twice():
    invs, _ = hundred()
    ids = {f"g{n}" for n in range(20)}
    r1 = apply_checkin(ev(), invs, ids)
    r2 = apply_checkin(r1.event, r1.invitations, ids)
    assert build_ledger([r2.event], r2.invitations, S) == build_ledger([r1.event], r1.invitations, S)


def test_checkin_does_not_mutate_inputs():
    invs = [inv(1)]
    e = ev()
    apply_checkin(e, invs, {"g1"})
    assert invs[0].status == St.REGISTERED and e.status == EventStatus.PLANNED


def test_cannot_checkin_settled_event():
    with pytest.raises(ValueError):
        apply_checkin(ev(status=EventStatus.SETTLED), [inv(1)], {"g1"})


def test_invoice_requires_held_event_and_settles():
    held = apply_checkin(ev(), [inv(1), inv(2)], {"g1", "g2"})
    with pytest.raises(ValueError):
        apply_invoice(ev(), held.invitations, 5800.0, 38.0, {}, settings=S)
    e, invs = apply_invoice(held.event, held.invitations, 5800.0, 38.0, {"g1": 180.0}, settings=S)
    assert e.status == EventStatus.SETTLED
    assert (e.actual_fixed_costs_eur, e.actual_per_head_variable_eur) == (5800.0, 38.0)
    by_guest = {i.guest_id: i for i in invs}
    assert by_guest["g1"].actual_individual_eur == 180.0
    assert by_guest["g2"].actual_individual_eur == 0.0  # not on the invoice -> no individual charge


def test_invoice_rejects_negative_amounts():
    held = apply_checkin(ev(), [inv(1)], {"g1"})
    with pytest.raises(ValueError):
        apply_invoice(held.event, held.invitations, -1.0, 38.0, {}, settings=S)


def test_eighty_percent_no_show_flags_retroactive_breaches():
    # 100 registered employees, no prior spend; planned share 125.71 + gift 25 = 150.71 -> 75% GREEN
    invs, guests = hundred()
    e = ev()
    before = build_ledger([e], invs, S)
    r = apply_checkin(e, invs, {f"g{n}" for n in range(20)})  # only 20 show up -> 340 + 25 = 365
    after = build_ledger([r.event], r.invitations, S)
    breaches = retroactive_breaches("e1", 2026, guests, before, after, S)
    assert {b.guest_id for b in breaches} == {f"g{n}" for n in range(20)}  # no-shows are not reported
    b = breaches[0]
    assert isinstance(b, Breach) and b.event_id == "e1"
    assert (b.light_before, b.light_after) == (Light.GREEN, Light.RED)
    assert b.used_before == pytest.approx(6000 / 70 + 40 + 25)
    assert b.used_after == pytest.approx(365.0)


def test_same_checkin_file_twice_gives_same_breaches_and_no_extras():
    invs, guests = hundred()
    e = ev()
    before = build_ledger([e], invs, S)
    ids = {f"g{n}" for n in range(20)}
    r1 = apply_checkin(e, invs, ids)
    r2 = apply_checkin(r1.event, r1.invitations, ids)
    b1 = retroactive_breaches("e1", 2026, guests, before, build_ledger([r1.event], r1.invitations, S), S)
    b2 = retroactive_breaches("e1", 2026, guests, before, build_ledger([r2.event], r2.invitations, S), S)
    assert b1 == b2 and len(b2) == 20


def test_no_breach_when_light_does_not_worsen_into_orange_or_red():
    # 60 of 100 attend: share 6000/60 + 40 + 25 = 165 -> 82.5% YELLOW: worse than GREEN but not a breach
    invs, guests = hundred()
    e = ev()
    before = build_ledger([e], invs, S)
    r = apply_checkin(e, invs, {f"g{n}" for n in range(60)})
    assert retroactive_breaches("e1", 2026, guests, before, build_ledger([r.event], r.invitations, S), S) == []


def test_already_red_before_and_after_is_not_a_new_breach():
    invs, guests = hundred()
    e = ev(fixed_costs_eur=60000.0)  # planned share 1000+ -> RED before
    before = build_ledger([e], invs, S)
    r = apply_checkin(e, invs, {f"g{n}" for n in range(20)})
    after = build_ledger([r.event], r.invitations, S)
    assert retroactive_breaches("e1", 2026, guests, before, after, S) == []


def test_breach_totals_include_spend_from_other_events_in_the_same_year():
    from eventcomp.models import Basis, EntryKind, LedgerEntry
    invs, guests = hundred()
    e = ev()
    prior = [LedgerEntry("g0", "old", 2026, EntryKind.SHARE, 40.0, Basis.SETTLED)]
    before = prior + build_ledger([e], invs, S)
    r = apply_checkin(e, invs, {"g0"})  # 6000/1 + 40 + 25 -> hugely RED
    after = prior + build_ledger([r.event], r.invitations, S)
    (b,) = retroactive_breaches("e1", 2026, guests, before, after, S)
    assert b.used_before == pytest.approx(40 + 150.714285, rel=1e-6)
    assert b.light_before == Light.YELLOW


NOW = datetime.datetime(2026, 12, 11, 8, 0)


def shares(entries):
    return [x for x in entries if x.kind == EntryKind.SHARE]


# --- C1: declined guests who show up -------------------------------------------------------------
def test_declined_guest_who_attends_becomes_attended_and_is_reported():
    invs = [inv(1), inv(3, St.DECLINED), inv(4, St.DECLINED)]
    r = apply_checkin(ev(), invs, {"g1", "g3"})
    assert {i.guest_id: i.status for i in r.invitations} == {
        "g1": St.ATTENDED, "g3": St.ATTENDED, "g4": St.DECLINED}
    assert r.declined_but_attended == ["g3"]
    assert r.not_invited_guest_ids == []


def test_declined_attendee_is_charged_and_counted_in_the_split():
    invs = [inv(n) for n in range(19)] + [inv(99, St.DECLINED)]
    ids = {f"g{n}" for n in range(19)} | {"g99"}
    r = apply_checkin(ev(), invs, ids)
    entries = shares(build_ledger([r.event], r.invitations, S))
    assert len(entries) == 20 and all(x.amount_eur == 6000 / 20 + 40 for x in entries)
    assert "g99" in {x.guest_id for x in entries}


def test_checkin_twice_with_declined_attendee_keeps_event_and_invitations_identical():
    invs = [inv(1), inv(2, St.DECLINED)]
    r1 = apply_checkin(ev(), invs, {"g1", "g2"})
    r2 = apply_checkin(r1.event, r1.invitations, {"g1", "g2"})
    assert (r1.event, r1.invitations) == (r2.event, r2.invitations)
    assert r1.declined_but_attended == r2.declined_but_attended == ["g2"]  # reported on every import


# --- C2: only registered guests can be no-shows ---------------------------------------------------
def fifty_registered_of_hundred_invited():
    return ([inv(n, St.REGISTERED) for n in range(50)] + [inv(n, St.INVITED) for n in range(50, 100)])


def test_invited_but_never_registered_guest_who_stays_away_remains_invited():
    r = apply_checkin(ev(), [inv(1, St.REGISTERED), inv(2, St.INVITED)], {"g3"})
    assert {i.guest_id: i.status for i in r.invitations} == {"g1": St.NO_SHOW, "g2": St.INVITED}


def test_unregistered_guest_who_attends_is_attended_without_was_registered():
    r = apply_checkin(ev(), [inv(1, St.INVITED)], {"g1"})
    (i,) = r.invitations
    assert i.status == St.ATTENDED and i.was_registered is False


def test_registered_method_splits_among_registered_not_all_invited():
    s = dataclasses.replace(S, allocation_method="registered")
    r = apply_checkin(ev(), fifty_registered_of_hundred_invited(), {f"g{n}" for n in range(20)})
    entries = shares(build_ledger([r.event], r.invitations, s))
    assert len(entries) == 20
    assert all(x.amount_eur == pytest.approx(160.0) for x in entries)  # 6000/50 + 40


def test_attendees_method_still_splits_among_attendees_only():
    r = apply_checkin(ev(), fifty_registered_of_hundred_invited(), {f"g{n}" for n in range(20)})
    assert all(x.amount_eur == 340.0 for x in shares(build_ledger([r.event], r.invitations, S)))


def test_checkin_twice_with_unregistered_invitees_is_identical():
    ids = {f"g{n}" for n in range(20)}
    r1 = apply_checkin(ev(), fifty_registered_of_hundred_invited(), ids)
    r2 = apply_checkin(r1.event, r1.invitations, ids)
    assert r1 == r2


# --- I2: corrected invoices -----------------------------------------------------------------------
def test_corrected_invoice_removes_an_individual_charge():
    held = apply_checkin(ev(), [inv(1, planned_individual_eur=150.0), inv(2)], {"g1", "g2"})
    e1, invs1 = apply_invoice(held.event, held.invitations, 5800.0, 38.0, {"g1": 400.0}, settings=S)
    first = [x for x in build_ledger([e1], invs1, S) if x.kind == EntryKind.INDIVIDUAL]
    assert [(x.guest_id, x.amount_eur) for x in first] == [("g1", 400.0)]
    e2, invs2 = apply_invoice(e1, invs1, 5800.0, 38.0, {}, settings=S)
    assert {i.guest_id: i.actual_individual_eur for i in invs2} == {"g1": 0.0, "g2": 0.0}
    assert [x for x in build_ledger([e2], invs2, S) if x.kind == EntryKind.INDIVIDUAL] == []


def test_invoice_with_individual_costs_for_an_uninvited_guest_is_rejected():
    held = apply_checkin(ev(), [inv(1)], {"g1"})
    with pytest.raises(ValueError, match="stranger"):
        apply_invoice(held.event, held.invitations, 5800.0, 38.0, {"stranger": 50.0}, settings=S)


# --- I3: walk-ins ---------------------------------------------------------------------------------
def test_walk_in_is_attended_manual_charged_and_counted_in_the_split():
    held = apply_checkin(ev(), [inv(n) for n in range(19)], {f"g{n}" for n in range(19)})
    walk_in = add_walk_in(held.event, "walkin", NOW)
    assert (walk_in.event_id, walk_in.guest_id, walk_in.status, walk_in.source, walk_in.created_at) == (
        "e1", "walkin", St.ATTENDED, InvitationSource.MANUAL, NOW)
    entries = shares(build_ledger([held.event], held.invitations + [walk_in], S))
    assert len(entries) == 20 and all(x.amount_eur == 340.0 for x in entries)  # 6000/20 + 40
    assert "walkin" in {x.guest_id for x in entries}


def test_walk_in_not_allowed_before_the_checkin():
    with pytest.raises(ValueError):
        add_walk_in(ev(status=EventStatus.PLANNED), "walkin", NOW)


# --- N2: walk-ins after the invoice -------------------------------------------------------------
def test_walk_in_after_invoice_is_charged_with_actual_costs():
    held = apply_checkin(ev(), [inv(n) for n in range(19)], {f"g{n}" for n in range(19)})
    settled, invs = apply_invoice(held.event, held.invitations, 5700.0, 38.0, {}, settings=S)
    walk_in = add_walk_in(settled, "walkin", NOW)
    assert walk_in.status == St.ATTENDED and walk_in.source == InvitationSource.MANUAL
    entries = shares(build_ledger([settled], invs + [walk_in], S))
    assert len(entries) == 20 and all(x.amount_eur == pytest.approx(5700 / 20 + 38) for x in entries)
    assert all(x.basis == Basis.SETTLED for x in entries)
    assert "walkin" in {x.guest_id for x in entries}


# --- N1: invoice without individual-cost data ----------------------------------------------------
def national_six_with_travel():
    e = ev(format=EventFormat.NATIONAL, planned_invites=6, fixed_costs_eur=1200.0, per_head_variable_eur=60.0)
    invs = [inv(n, planned_individual_eur=300.0) for n in range(6)]
    return apply_checkin(e, invs, {f"g{n}" for n in range(6)})


def individuals(entries):
    return {x.guest_id: (x.amount_eur, x.basis) for x in entries if x.kind == EntryKind.INDIVIDUAL}


def test_invoice_without_individual_data_keeps_planned_travel():
    held = national_six_with_travel()
    settled, invs = apply_invoice(held.event, held.invitations, 1100.0, 55.0, None, settings=S)
    assert settled.status == EventStatus.SETTLED
    assert individuals(build_ledger([settled], invs, S)) == {
        f"g{n}": (300.0, Basis.SETTLED) for n in range(6)}


def test_invoice_without_individual_data_keeps_earlier_actual_amounts():
    held = national_six_with_travel()
    e1, invs1 = apply_invoice(held.event, held.invitations, 1100.0, 55.0, {"g0": 410.0}, settings=S)
    e2, invs2 = apply_invoice(e1, invs1, 1000.0, 50.0, None, settings=S)
    by_guest = {i.guest_id: i.actual_individual_eur for i in invs2}
    assert by_guest == {"g0": 410.0, **{f"g{n}": 0.0 for n in range(1, 6)}}
    assert e2.actual_fixed_costs_eur == 1000.0



def test_the_invoice_stamps_the_split_settings_on_the_event():
    # decision D17: the settings in force when the invoice is imported are frozen with the event
    invs, _ = hundred()
    held = apply_checkin(ev(), invs, {"g0"})
    s = dataclasses.replace(S, allocation_method="registered", count_individual_costs=False)
    e, _ = apply_invoice(held.event, held.invitations, 5800.0, 38.0, None, settings=s)
    assert (e.settled_allocation_method, e.settled_count_individual_costs) == ("registered", False)



# --- review minor 14: a corrected check-in list --------------------------------------------------
def test_corrected_checkin_restores_a_declined_guest():
    wrong = apply_checkin(ev(), [inv(1), inv(2, St.DECLINED)], {"g1", "g2"})  # g2 listed by mistake
    fixed = apply_checkin(wrong.event, wrong.invitations, {"g1"})
    assert {i.guest_id: i.status for i in fixed.invitations} == {"g1": St.ATTENDED, "g2": St.DECLINED}
    assert fixed.declined_but_attended == []


def test_corrected_checkin_restores_a_registered_then_declined_guest():
    registered_then_declined = Invitation("i2", "e1", "g2", St.DECLINED, was_registered=True)
    wrong = apply_checkin(ev(), [inv(1), registered_then_declined], {"g1", "g2"})
    fixed = apply_checkin(wrong.event, wrong.invitations, {"g1"})
    assert {i.guest_id: i.status for i in fixed.invitations}["g2"] == St.DECLINED  # not a no-show


def test_corrected_checkin_removes_a_walk_in_who_is_no_longer_listed():
    held = apply_checkin(ev(), [inv(1)], {"g1", "g7"})
    walk_in = add_walk_in(held.event, "g7", NOW)
    fixed = apply_checkin(held.event, held.invitations + [walk_in], {"g1"})
    assert [i.guest_id for i in fixed.invitations] == ["g1"]
    assert fixed.removed_walk_in_ids == [walk_in.id]


def test_apply_invoice_stores_invoiced_categories():
    held = apply_checkin(ev(), [inv(1)], {"g1"})
    venue, hospitality, side = CostCategory.VENUE_CONTENT, CostCategory.HOSPITALITY, CostCategory.SIDE_PROGRAM
    settled, _ = apply_invoice(held.event, held.invitations, 5800.0, 38.0, None, settings=S,
                               fixed_by_category={venue: 4800.0, hospitality: 200.0, side: 800.0},
                               per_head_by_category={venue: 0.0, hospitality: 30.0, side: 8.0})
    assert (settled.actual_fixed_hospitality_eur, settled.actual_fixed_side_program_eur,
            settled.actual_per_head_side_program_eur) == (200.0, 800.0, 8.0)


def test_apply_invoice_without_categories_leaves_them_unset():
    held = apply_checkin(ev(), [inv(1)], {"g1"})
    settled, _ = apply_invoice(held.event, held.invitations, 5800.0, 38.0, None, settings=S)
    assert (settled.actual_fixed_hospitality_eur, settled.actual_fixed_side_program_eur,
            settled.actual_per_head_side_program_eur) == (None, None, None)


def test_a_corrected_invoice_without_categories_clears_the_earlier_categories():
    held = apply_checkin(ev(), [inv(1)], {"g1"})
    parts = {c: 1.0 for c in CostCategory}
    first, invs = apply_invoice(held.event, held.invitations, 5800.0, 38.0, None, settings=S,
                                fixed_by_category=parts, per_head_by_category=parts)
    assert first.actual_fixed_side_program_eur == 1.0
    second, _ = apply_invoice(first, invs, 5800.0, 38.0, None, settings=S)
    assert (second.actual_fixed_hospitality_eur, second.actual_fixed_side_program_eur,
            second.actual_per_head_side_program_eur) == (None, None, None)
