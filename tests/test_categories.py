import dataclasses
from datetime import date

import pytest

from eventcomp.categories import (actual_parts, category_breakdown, counted_total, planned_parts,
                                  share_by_category)
from eventcomp.costs import planned_share, planned_share_by_category, small_event_warning, validate_event
from eventcomp.ledger import event_entries
from eventcomp.models import (CostCategory, EntryKind, Event, EventFormat, EventStatus, Invitation,
                              InvitationStatus as St)
from eventcomp.settings import default_settings

E = Event("e", "T", date(2026, 6, 1), "Hannover", "North", "bank-1", "digital", EventFormat.REGIONAL, 100,
          6000.0, 40.0, 25.0, fixed_side_program_eur=1000.0, per_head_side_program_eur=10.0)
V, H, S = CostCategory.VENUE_CONTENT, CostCategory.HOSPITALITY, CostCategory.SIDE_PROGRAM


def settled(**kw) -> Event:
    base = dict(status=EventStatus.SETTLED, actual_fixed_costs_eur=5800.0, actual_per_head_variable_eur=38.0)
    base.update(kw)
    return dataclasses.replace(E, **base)


def attended(n: int, event_id: str = "e") -> list[Invitation]:
    return [Invitation(f"i{k}", event_id, f"g{k}", St.ATTENDED) for k in range(n)]


def test_planned_parts_split_the_totals():
    assert planned_parts(E) == ({V: 5000.0, H: 0.0, S: 1000.0}, {V: 0.0, H: 30.0, S: 10.0})


def test_planned_share_by_category_sums_to_the_old_share():
    by = planned_share_by_category(E, default_settings())
    assert by[V] == pytest.approx(5000 / 70) and by[H] == pytest.approx(30.0) and by[S] == pytest.approx(1000 / 70 + 10)
    assert planned_share(E, default_settings()) == pytest.approx(6000 / 70 + 40)


def test_excluding_venue_and_content_lowers_the_counted_share():
    s = dataclasses.replace(default_settings(), counted_categories=(H, S))
    assert planned_share(E, s) == pytest.approx(30 + 1000 / 70 + 10)


def test_actual_parts_follow_planned_proportions_without_invoiced_categories():
    fixed, per_head = actual_parts(settled())
    assert fixed[S] == pytest.approx(5800 / 6) and fixed[V] == pytest.approx(5800 * 5 / 6)
    assert per_head[S] == pytest.approx(9.5) and per_head[H] == pytest.approx(28.5)


def test_actual_parts_use_invoiced_categories():
    invoiced = settled(actual_fixed_hospitality_eur=0.0, actual_fixed_side_program_eur=1000.0,
                       actual_per_head_side_program_eur=0.0)
    assert actual_parts(invoiced) == ({V: 4800.0, H: 0.0, S: 1000.0}, {V: 0.0, H: 38.0, S: 0.0})


def test_actual_parts_count_missing_categories_as_zero_when_any_is_invoiced():  # ruling R3
    only_one = settled(actual_fixed_side_program_eur=800.0)
    assert actual_parts(only_one) == ({V: 5000.0, H: 0.0, S: 800.0}, {V: 0.0, H: 38.0, S: 0.0})


def test_actual_parts_fall_back_to_the_planned_totals():
    assert actual_parts(dataclasses.replace(E, status=EventStatus.SETTLED)) == planned_parts(E)


def test_zero_planned_totals_put_actual_costs_into_venue_and_hospitality():
    bare = settled(fixed_costs_eur=0.0, per_head_variable_eur=0.0, fixed_side_program_eur=0.0,
                   per_head_side_program_eur=0.0)
    assert actual_parts(bare) == ({V: 5800.0, H: 0.0, S: 0.0}, {V: 0.0, H: 38.0, S: 0.0})


def test_share_by_category_and_counted_total():
    share = share_by_category({V: 4800.0, H: 0.0, S: 1000.0}, {V: 0.0, H: 38.0, S: 0.0}, 20)
    assert share == {V: 240.0, H: 38.0, S: 50.0}
    only_hs = dataclasses.replace(default_settings(), counted_categories=(H, S))
    assert counted_total(share, default_settings()) == 328.0 and counted_total(share, only_hs) == 88.0


@pytest.mark.parametrize("change, message", [
    ({"fixed_side_program_eur": -1.0}, "Hospitality and side program parts must not be negative."),
    ({"fixed_hospitality_eur": 5500.0}, "The hospitality and side program parts of the fixed costs must not exceed the fixed costs."),
    ({"per_head_side_program_eur": 41.0}, "The side program part of the cost per head must not exceed the cost per head."),
])
def test_validate_event_checks_the_parts(change, message):
    assert message in validate_event(dataclasses.replace(E, **change))


def test_valid_parts_raise_no_error():
    assert validate_event(E) == []


def share_entry(event: Event, s=None) -> float:
    entries = event_entries(event, attended(20), s or default_settings())
    return next(x.amount_eur for x in entries if x.guest_id == "g0" and x.kind == EntryKind.SHARE)


def test_settled_ledger_counts_only_counted_categories():
    invoiced = settled(actual_fixed_hospitality_eur=0.0, actual_fixed_side_program_eur=1000.0,
                       actual_per_head_side_program_eur=0.0)
    assert share_entry(invoiced) == pytest.approx((4800 + 1000) / 20 + 38)
    no_venue = dataclasses.replace(default_settings(), counted_categories=(H, S))
    assert share_entry(invoiced, no_venue) == pytest.approx(1000 / 20 + 38)


def test_hannover_numbers_do_not_change_with_all_categories_counted():
    assert share_entry(dataclasses.replace(E, status=EventStatus.HELD)) == pytest.approx(6000 / 20 + 40)
    assert share_entry(settled()) == pytest.approx(5800 / 20 + 38)


def test_category_breakdown_sums_to_the_ledger_share():
    for event in (dataclasses.replace(E, status=EventStatus.HELD), settled()):
        by = category_breakdown(event, attended(20), default_settings())
        assert set(by) == {f"g{k}" for k in range(20)}
        assert sum(by["g0"].values()) == pytest.approx(share_entry(event))


def test_category_breakdown_for_a_planned_event_lists_registered_guests_only():
    invs = [Invitation("a", "e", "reg", St.REGISTERED), Invitation("b", "e", "inv", St.INVITED)]
    by = category_breakdown(E, invs, default_settings())
    assert by == {"reg": planned_share_by_category(E, default_settings())}


def test_category_breakdown_is_not_filtered_by_counted_categories():
    no_venue = dataclasses.replace(default_settings(), counted_categories=(H, S))
    by = category_breakdown(settled(), attended(20), no_venue)
    assert by["g0"][V] == pytest.approx(5800 * 5 / 6 / 20)


def test_small_event_warning_uses_counted_categories():
    small = dataclasses.replace(E, planned_invites=5, fixed_costs_eur=1000.0, fixed_side_program_eur=0.0,
                                per_head_variable_eur=20.0, per_head_side_program_eur=0.0, gift_value_eur=0.0)
    assert small_event_warning(small, default_settings()).base_per_head == pytest.approx(220.0)
    s = dataclasses.replace(default_settings(), counted_categories=(H, S))
    assert small_event_warning(small, s).base_per_head == pytest.approx(20.0)
