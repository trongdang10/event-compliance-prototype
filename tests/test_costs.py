import dataclasses
import datetime

import pytest

from eventcomp.costs import (InvalidEventError, expected_attendance_rate, planned_cost,
                             planned_share, small_event_warning, validate_event)
from eventcomp.models import Event, EventFormat, Invitation, InvitationStatus
from eventcomp.settings import default_settings


def ev(**kw) -> Event:
    base = dict(id="e1", title="Forum", date=datetime.date(2026, 12, 10), city="Hannover",
                macro_region="North", host_organisation_id="o1", topic="digital",
                format=EventFormat.REGIONAL, planned_invites=100, fixed_costs_eur=6000.0,
                per_head_variable_eur=40.0, gift_value_eur=25.0)
    base.update(kw)
    return Event(**base)


def test_planned_share_large_event_uses_70_percent():
    assert planned_share(ev(), default_settings()) == pytest.approx(6000 / 70 + 40)  # 125.714...


def test_planned_share_small_event_uses_90_percent():
    e = ev(planned_invites=5, fixed_costs_eur=1000, per_head_variable_eur=50)
    assert planned_share(e, default_settings()) == pytest.approx(1000 / 4.5 + 50)


def test_event_rate_overrides_history_and_default():
    assert expected_attendance_rate(ev(expected_attendance_rate=0.5), default_settings(), history_rate=0.8) == 0.5
    assert expected_attendance_rate(ev(), default_settings(), history_rate=0.8) == 0.8


def test_planned_cost_gift_only_for_recipient_and_individual_toggle():
    s = default_settings()
    e = ev()
    inv = Invitation("i1", e.id, "g1", InvitationStatus.INVITED, receives_gift=False, planned_individual_eur=120.0)
    assert planned_cost(e, inv, s) == pytest.approx(planned_share(e, s) + 120.0)
    s_off = dataclasses.replace(s, count_individual_costs=False)
    assert planned_cost(e, dataclasses.replace(inv, receives_gift=True), s_off) == pytest.approx(planned_share(e, s) + 25)


def test_zero_planned_invites_raises_validation_error_not_zero_division():
    with pytest.raises(InvalidEventError):
        planned_share(ev(planned_invites=0), default_settings())


@pytest.mark.parametrize("change", [
    {"planned_invites": 0}, {"fixed_costs_eur": -1.0}, {"per_head_variable_eur": -1.0},
    {"gift_value_eur": -1.0}, {"expected_attendance_rate": 0.0}, {"expected_attendance_rate": 1.5}])
def test_validate_event_reports_nonsense(change):
    assert validate_event(ev(**change)) != []


def test_validate_event_accepts_good_event_and_rate_of_one():
    assert validate_event(ev()) == []
    assert validate_event(ev(expected_attendance_rate=1.0)) == []


def test_small_event_warning_five_guests_includes_the_gift():
    # fixed 1000, variable 50, gift 25: the gift counts toward each guest's limit, so it is in every figure
    w = small_event_warning(ev(planned_invites=5, fixed_costs_eur=1000, per_head_variable_eur=50), default_settings())
    assert (w.base_per_head, w.per_head_missing_1) == (275.0, 325.0)
    assert w.per_head_missing_2 == pytest.approx(1000 / 3 + 75)
    assert w.increase_pct_missing_1 == pytest.approx(50 / 275)


def test_small_event_warning_shows_the_planned_cost_used_for_the_lights():
    # review example: 8 planned, fixed 400, variable 40, gift 25; lights use 90% expected attendance
    w = small_event_warning(ev(planned_invites=8, fixed_costs_eur=400, per_head_variable_eur=40), default_settings())
    assert w.planned_per_guest == pytest.approx(120.555556, abs=1e-6)  # 400 / 7.2 + 40 + 25
    assert w.base_per_head == pytest.approx(115.0)                     # 400 / 8 + 40 + 25


def test_small_event_warning_two_guests_has_no_missing_2_and_one_guest_is_safe():
    s = default_settings()
    w = small_event_warning(ev(planned_invites=2, fixed_costs_eur=100, per_head_variable_eur=10), s)
    assert w.per_head_missing_2 is None
    # one planned guest: missing 1 would divide by zero -> must not crash
    small_event_warning(ev(planned_invites=1, fixed_costs_eur=100, per_head_variable_eur=10), s)


def test_no_warning_for_large_event():
    assert small_event_warning(ev(), default_settings()) is None


def test_small_large_boundary_at_nine_and_ten_planned_invites():
    s = default_settings()
    nine = ev(planned_invites=9, fixed_costs_eur=900.0, per_head_variable_eur=0.0)
    ten = ev(planned_invites=10, fixed_costs_eur=900.0, per_head_variable_eur=0.0)
    assert planned_share(nine, s) == pytest.approx(900 / (9 * 0.9))
    assert planned_share(ten, s) == pytest.approx(900 / (10 * 0.7))
    assert small_event_warning(nine, s) is not None
    assert small_event_warning(ten, s) is None


def test_one_guest_warning_is_infinite_and_has_no_second_scenario():
    w = small_event_warning(ev(planned_invites=1, fixed_costs_eur=100.0, per_head_variable_eur=10.0),
                            default_settings())
    assert w.per_head_missing_1 == float("inf")
    assert w.per_head_missing_2 is None


@pytest.mark.parametrize("bad", [0.0, -0.2, 1.5])
def test_resolved_rate_outside_range_raises_validation_error(bad):
    s = default_settings()
    with pytest.raises(InvalidEventError):
        expected_attendance_rate(ev(), s, history_rate=bad)
    with pytest.raises(InvalidEventError):
        planned_share(ev(), s, history_rate=bad)
    with pytest.raises(InvalidEventError):
        expected_attendance_rate(ev(), dataclasses.replace(s, attendance_rate_large=bad))
    with pytest.raises(InvalidEventError):
        expected_attendance_rate(ev(planned_invites=5), dataclasses.replace(s, attendance_rate_small=bad))
