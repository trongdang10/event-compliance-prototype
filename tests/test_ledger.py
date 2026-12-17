import dataclasses
import datetime

import pytest

from eventcomp.costs import planned_cost, planned_share
from eventcomp.ledger import (allocation_count, build_ledger, event_entries, gift_total, pending_reference,
                              used_budget)
from eventcomp.models import (Basis, EntryKind, Event, EventFormat, EventStatus, Invitation,
                              InvitationStatus as St, LedgerEntry)
from eventcomp.settings import default_settings

S = default_settings()


def ev(**kw) -> Event:
    base = dict(id="e1", title="Forum", date=datetime.date(2026, 12, 10), city="Hannover",
                macro_region="North", host_organisation_id="o1", topic="digital",
                format=EventFormat.REGIONAL, planned_invites=100, fixed_costs_eur=6000.0,
                per_head_variable_eur=40.0, gift_value_eur=25.0)
    base.update(kw)
    return Event(**base)


def inv(guest: str, status: St, event_id: str = "e1", **kw) -> Invitation:
    return Invitation(f"i-{event_id}-{guest}", event_id, guest, status, **kw)


def by_kind(entries, guest):
    return {e.kind: e for e in entries if e.guest_id == guest}


def test_invited_reserves_nothing_registered_reserves_planned_cost():
    e = ev()
    entries = event_entries(e, [inv("invited", St.INVITED), inv("reg", St.REGISTERED)], S)
    assert [x for x in entries if x.guest_id == "invited"] == []
    mine = by_kind(entries, "reg")
    assert mine[EntryKind.SHARE].amount_eur == pytest.approx(planned_share(e, S))
    assert mine[EntryKind.GIFT].amount_eur == 25.0
    assert {x.basis for x in entries} == {Basis.RESERVED}
    assert {x.year for x in entries} == {2026}


def test_declined_counts_nothing():
    assert event_entries(ev(), [inv("g", St.DECLINED)], S) == []


def test_planned_individual_costs_reserved_only_when_counted():
    i = inv("g", St.REGISTERED, planned_individual_eur=150.0, receives_gift=False)
    assert by_kind(event_entries(ev(), [i], S), "g")[EntryKind.INDIVIDUAL].amount_eur == 150.0
    s_off = dataclasses.replace(S, count_individual_costs=False)
    kinds = by_kind(event_entries(ev(), [i], s_off), "g")
    assert EntryKind.INDIVIDUAL not in kinds and EntryKind.GIFT not in kinds


def held_event_invitations():
    return ([inv(f"a{n}", St.ATTENDED) for n in range(20)]
            + [inv(f"n{n}", St.NO_SHOW) for n in range(80)])


def test_held_event_splits_fixed_costs_among_attendees():
    entries = event_entries(ev(status=EventStatus.HELD), held_event_invitations(), S)
    shares = [e for e in entries if e.kind == EntryKind.SHARE]
    assert len(shares) == 20
    assert all(e.amount_eur == 340.0 and e.basis == Basis.PROVISIONAL for e in shares)
    assert not any(e.guest_id.startswith("n") for e in entries)  # no-shows get nothing


def test_registered_method_splits_among_all_registered():
    s = dataclasses.replace(S, allocation_method="registered")
    invs = held_event_invitations()
    assert allocation_count(invs, "registered") == 100
    assert allocation_count(invs, "attendees") == 20
    shares = [e for e in event_entries(ev(status=EventStatus.HELD), invs, s) if e.kind == EntryKind.SHARE]
    assert len(shares) == 20 and all(e.amount_eur == 100.0 for e in shares)


def test_registered_method_counts_registered_status_too():
    assert allocation_count([inv("a", St.REGISTERED), inv("b", St.DECLINED), inv("c", St.INVITED)],
                            "registered") == 1


def test_settled_uses_actual_costs():
    e = ev(status=EventStatus.SETTLED, actual_fixed_costs_eur=5000.0, actual_per_head_variable_eur=35.0)
    shares = [x for x in event_entries(e, held_event_invitations(), S) if x.kind == EntryKind.SHARE]
    assert len(shares) == 20
    assert all(x.amount_eur == 285.0 and x.basis == Basis.SETTLED for x in shares)


def test_event_nobody_attended_produces_no_entries():
    invs = [inv(f"n{n}", St.NO_SHOW) for n in range(5)]
    assert event_entries(ev(status=EventStatus.HELD), invs, S) == []
    assert event_entries(ev(status=EventStatus.SETTLED, actual_fixed_costs_eur=1.0,
                            actual_per_head_variable_eur=1.0), invs, S) == []


def test_gift_only_for_recipients_in_held_event():
    invs = [inv("a", St.ATTENDED), inv("b", St.ATTENDED, receives_gift=False)]
    entries = event_entries(ev(status=EventStatus.HELD), invs, S)
    assert EntryKind.GIFT in by_kind(entries, "a")
    assert EntryKind.GIFT not in by_kind(entries, "b")


def test_individual_costs_toggle_and_actual_precedence():
    e = ev(status=EventStatus.HELD)
    i = inv("a", St.ATTENDED, planned_individual_eur=150.0, actual_individual_eur=180.0)
    assert by_kind(event_entries(e, [i], S), "a")[EntryKind.INDIVIDUAL].amount_eur == 180.0
    no_actual = dataclasses.replace(i, actual_individual_eur=None)
    assert by_kind(event_entries(e, [no_actual], S), "a")[EntryKind.INDIVIDUAL].amount_eur == 150.0
    s_off = dataclasses.replace(S, count_individual_costs=False)
    assert EntryKind.INDIVIDUAL not in by_kind(event_entries(e, [i], s_off), "a")


def test_used_budget_is_per_calendar_year_and_can_exclude_event():
    e2025 = ev(id="e2025", date=datetime.date(2025, 12, 10), status=EventStatus.SETTLED,
               actual_fixed_costs_eur=75.0, actual_per_head_variable_eur=0.0, gift_value_eur=25.0)
    e2026 = ev(id="e2026", date=datetime.date(2026, 1, 15), status=EventStatus.SETTLED,
               actual_fixed_costs_eur=55.0, actual_per_head_variable_eur=0.0, gift_value_eur=25.0)
    invs = [inv("g1", St.ATTENDED, "e2025"), inv("g1", St.ATTENDED, "e2026")]
    ledger = build_ledger([e2025, e2026], invs, S)
    assert used_budget("g1", 2026, ledger) == 80.0
    assert used_budget("g1", 2025, ledger) == 100.0
    assert used_budget("g1", 2026, ledger, exclude_event_id="e2026") == 0.0
    assert used_budget("someone-else", 2026, ledger) == 0.0


def test_pending_reference_sums_only_invited_planned_events_in_year():
    e1 = ev(id="e1")
    e2 = ev(id="e2", fixed_costs_eur=0.0, per_head_variable_eur=10.0, date=datetime.date(2026, 3, 1))
    e5 = ev(id="e5", date=datetime.date(2026, 5, 1))  # known planned event, guest is REGISTERED there
    e_other_year = ev(id="e3", date=datetime.date(2027, 3, 1))
    e_held = ev(id="e4", status=EventStatus.HELD)
    events = [e1, e2, e5, e_other_year, e_held]
    invs = [inv("g", St.INVITED, "e1"), inv("g", St.INVITED, "e2"), inv("g", St.REGISTERED, "e5"),
            inv("g", St.DECLINED, "e5x"), inv("g", St.INVITED, "e3"), inv("g", St.INVITED, "e4"),
            inv("other", St.INVITED, "e1")]
    expected = planned_cost(e1, invs[0], S) + planned_cost(e2, invs[1], S)
    assert pending_reference("g", 2026, events, invs, S) == pytest.approx(expected)


def test_one_guest_moves_reserved_then_provisional_then_settled():
    e = ev()
    registered = inv("g", St.REGISTERED)
    planned = build_ledger([e], [registered], S)
    assert {x.basis for x in planned} == {Basis.RESERVED}
    attended = dataclasses.replace(registered, status=St.ATTENDED)
    held = build_ledger([dataclasses.replace(e, status=EventStatus.HELD)], [attended], S)
    assert {x.basis for x in held} == {Basis.PROVISIONAL}
    settled_event = dataclasses.replace(e, status=EventStatus.SETTLED, actual_fixed_costs_eur=5000.0,
                                        actual_per_head_variable_eur=35.0)
    settled = build_ledger([settled_event], [attended], S)
    assert {x.basis for x in settled} == {Basis.SETTLED}
    assert used_budget("g", 2026, settled) == pytest.approx(5000 + 35 + 25)


def test_five_guest_event_with_one_absence_gives_300_provisional_share():
    e = ev(planned_invites=5, fixed_costs_eur=1000.0, per_head_variable_eur=50.0, status=EventStatus.HELD)
    invs = [inv(f"a{n}", St.ATTENDED) for n in range(4)] + [inv("absent", St.NO_SHOW)]
    shares = [x for x in build_ledger([e], invs, S) if x.kind == EntryKind.SHARE]
    assert len(shares) == 4
    assert all(x.amount_eur == 300.0 and x.basis == Basis.PROVISIONAL for x in shares)


def test_duplicate_invitation_for_same_guest_and_event_is_rejected():
    twin = Invitation("another-id", "e1", "g", St.REGISTERED)
    with pytest.raises(ValueError, match="[Dd]uplicate"):
        build_ledger([ev()], [inv("g", St.REGISTERED), twin], S)


def test_same_guest_on_different_events_is_not_a_duplicate():
    e2 = ev(id="e2")
    assert build_ledger([ev(), e2], [inv("g", St.REGISTERED, "e1"), inv("g", St.REGISTERED, "e2")], S)


def test_build_ledger_ignores_invitations_of_unknown_events():
    assert build_ledger([ev()], [inv("g", St.REGISTERED, "missing")], S) == []



# --- review 2026-12-01: decision D17 ---------------------------------------------------------------
def settled_event(**stamps):
    return ev(status=EventStatus.SETTLED, actual_fixed_costs_eur=5800.0, actual_per_head_variable_eur=38.0, **stamps)


def test_a_settled_event_keeps_the_split_it_was_settled_with():
    invs = [inv("a", St.ATTENDED, actual_individual_eur=100.0), inv("b", St.NO_SHOW, was_registered=True)]
    later = dataclasses.replace(S, allocation_method="registered", count_individual_costs=False)
    e = settled_event(settled_allocation_method="attendees", settled_count_individual_costs=True)
    a = by_kind(event_entries(e, invs, later), "a")
    assert a[EntryKind.SHARE].amount_eur == pytest.approx(5800 / 1 + 38)
    assert a[EntryKind.INDIVIDUAL].amount_eur == 100.0


def test_a_settled_event_without_stamps_follows_the_current_settings():
    # databases made before D17
    invs = [inv("a", St.ATTENDED, actual_individual_eur=100.0), inv("b", St.NO_SHOW, was_registered=True)]
    later = dataclasses.replace(S, allocation_method="registered", count_individual_costs=False)
    a = by_kind(event_entries(settled_event(), invs, later), "a")
    assert a[EntryKind.SHARE].amount_eur == pytest.approx(5800 / 2 + 38) and EntryKind.INDIVIDUAL not in a


def test_gift_total_counts_gift_entries_of_the_year():
    def gift(guest, event, year, amount):
        return LedgerEntry(guest, event, year, EntryKind.GIFT, amount, Basis.SETTLED)
    ledger = [gift("g", "e1", 2026, 30.0), gift("g", "e2", 2026, 25.0), gift("g", "e3", 2025, 99.0),
              gift("other", "e1", 2026, 40.0), LedgerEntry("g", "e1", 2026, EntryKind.SHARE, 500.0, Basis.SETTLED)]
    assert gift_total("g", 2026, ledger) == 55.0
    assert gift_total("g", 2026, ledger, exclude_event_id="e2") == 30.0
    assert gift_total("nobody", 2026, ledger) == 0.0
