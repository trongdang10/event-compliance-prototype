import dataclasses
import datetime

import pytest

from eventcomp.costs import planned_share
from eventcomp.ledger import build_ledger
from eventcomp.lights import PUBLIC_OFFICE_REASON, Action, classify, light_for_invitation, light_for_total, required_action
from eventcomp.models import (Basis, EntryKind, Event, EventFormat, Guest, Invitation,
                              InvitationStatus as St, LedgerEntry, Light, Tier)
from eventcomp.settings import default_settings

S = default_settings()


def ev(**kw) -> Event:
    base = dict(id="e1", title="Forum", date=datetime.date(2026, 12, 10), city="Hannover",
                macro_region="North", host_organisation_id="o1", topic="digital",
                format=EventFormat.REGIONAL, planned_invites=100, fixed_costs_eur=6000.0,
                per_head_variable_eur=40.0, gift_value_eur=25.0)
    base.update(kw)
    return Event(**base)


def guest(**kw) -> Guest:
    base = dict(id="g1", name="A", email="a@x.de", organisation_id="o1", tier=Tier.EMPLOYEE, macro_region="North")
    base.update(kw)
    return Guest(**base)


def settled(guest_id, amount, year=2026, event_id="old"):
    return LedgerEntry(guest_id, event_id, year, EntryKind.SHARE, amount, Basis.SETTLED)


@pytest.mark.parametrize("ratio,expected", [
    (0.7999, Light.GREEN), (0.80, Light.YELLOW), (1.00, Light.YELLOW),
    (1.0001, Light.ORANGE), (1.10, Light.ORANGE), (1.1001, Light.RED)])
def test_threshold_boundaries(ratio, expected):
    assert classify(ratio, tolerance=0.10, yellow_from=0.80) == expected


def test_required_action_mapping_without_hard_block():
    assert [required_action(l, S) for l in Light] == [
        Action.ALLOW, Action.WARN, Action.NEEDS_APPROVAL, Action.NEEDS_JUSTIFIED_APPROVAL]


def test_hard_block_blocks_orange_and_red_only():
    s = dataclasses.replace(S, hard_block=True)
    assert [required_action(l, s) for l in Light] == [Action.ALLOW, Action.WARN, Action.BLOCKED, Action.BLOCKED]


def test_employee_with_prior_spend_turns_orange():
    inv = Invitation("i1", "e1", "g1", St.INVITED, receives_gift=False)
    r = light_for_invitation(guest(), ev(), inv, [settled("g1", 80.0)], S)
    assert r.used_eur == 80.0
    assert r.this_event_eur == pytest.approx(planned_share(ev(), S))
    assert r.limit_eur == 200.0
    assert r.ratio == pytest.approx((80 + 125.714285) / 200, rel=1e-6)  # 1.0286
    assert r.light == Light.ORANGE and r.action == Action.NEEDS_APPROVAL


def test_gift_pushes_same_guest_to_red():
    inv = Invitation("i1", "e1", "g1", St.INVITED, receives_gift=True)
    assert light_for_invitation(guest(), ev(), inv, [settled("g1", 80.0)], S).light == Light.RED


def test_limit_override_changes_ratio():
    inv = Invitation("i1", "e1", "g1", St.INVITED)
    r = light_for_invitation(guest(limit_override=1000.0), ev(), inv, [], S)
    assert r.limit_eur == 1000.0 and r.light == Light.GREEN


def test_registered_guest_is_not_double_counted():
    e = ev()
    registered = Invitation("i1", "e1", "g1", St.REGISTERED)
    ledger = build_ledger([e], [registered], S)
    assert ledger  # reserved entries for this very event exist
    r = light_for_invitation(guest(), e, registered, ledger, S)
    assert r.used_eur == 0.0


def test_december_event_uses_its_own_year_even_if_checked_in_january():
    inv = Invitation("i1", "e1", "g1", St.INVITED, receives_gift=False)
    e = ev(date=datetime.date(2025, 12, 5))
    r = light_for_invitation(guest(), e, inv, [settled("g1", 190.0, year=2026)], S)
    assert r.used_eur == 0.0 and r.light == Light.GREEN
    r_2025 = light_for_invitation(guest(), e, inv, [settled("g1", 190.0, year=2025)], S)
    assert r_2025.used_eur == 190.0 and r_2025.light == Light.RED


def test_zero_limit_override_is_red_not_zero_division():
    inv = Invitation("i1", "e1", "g1", St.INVITED)
    assert light_for_invitation(guest(limit_override=0.0), ev(), inv, [], S).light == Light.RED


def test_light_for_total_uses_year_and_limit():
    ledger = [settled("g1", 170.0), settled("g1", 500.0, year=2025, event_id="older")]
    assert light_for_total(guest(), 2026, ledger, S) == Light.YELLOW  # 170/200 = 0.85
    assert light_for_total(guest(), 2025, ledger, S) == Light.RED
    assert light_for_total(guest(), 2024, ledger, S) == Light.GREEN


def test_tolerance_zero_has_no_orange_band():
    assert classify(0.99, tolerance=0.0, yellow_from=0.80) == Light.YELLOW
    assert classify(1.0, tolerance=0.0, yellow_from=0.80) == Light.YELLOW
    assert classify(1.0001, tolerance=0.0, yellow_from=0.80) == Light.RED


@pytest.mark.parametrize("ratio,expected", [
    (0.8 - 1e-12, Light.YELLOW), (0.8 - 1e-6, Light.GREEN),
    (1.0 + 1e-12, Light.YELLOW), (1.0 + 1e-6, Light.ORANGE),
    (1.1 + 1e-12, Light.ORANGE), (1.1 + 1e-6, Light.RED)])
def test_float_noise_does_not_move_a_boundary(ratio, expected):
    assert classify(ratio, tolerance=0.10, yellow_from=0.80) == expected


# Cent amounts that add up to exactly 160.00 / 200.00 / 220.00 in decimal but not in binary floats.
@pytest.mark.parametrize("used_cents,this_cents,expected", [
    ([579, 2047], [9152, 3949, 273], Light.YELLOW),             # 160.00 / 200 = 0.80
    ([1403, 2446], [5117, 5207, 5827], Light.YELLOW),           # 200.00 / 200 = 1.00
    ([1399, 2868], [6818, 6423, 4492], Light.ORANGE),            # 220.00 / 200 = 1.10
])
def test_exact_cent_boundaries_survive_float_addition(used_cents, this_cents, expected):
    share, gift, individual = (c / 100 for c in this_cents)
    e = ev(fixed_costs_eur=0.0, per_head_variable_eur=share, gift_value_eur=gift)
    inv = Invitation("i1", "e1", "g1", St.INVITED, planned_individual_eur=individual)
    ledger = [settled("g1", c / 100, event_id=f"old{n}") for n, c in enumerate(used_cents)]
    r = light_for_invitation(guest(), e, inv, ledger, S)
    assert r.ratio == pytest.approx((sum(used_cents) + sum(this_cents)) / 100 / 200)
    assert r.light == expected


def test_public_office_holder_is_red_with_the_reason():
    inv = Invitation("i1", "e1", "g1", St.INVITED, receives_gift=False)
    r = light_for_invitation(guest(holds_public_office=True), ev(), inv, [], S)
    assert (r.light, r.forced_reason) == (Light.RED, PUBLIC_OFFICE_REASON)
    assert PUBLIC_OFFICE_REASON == "Public office holder: Compliance approval required"
    assert r.action == Action.NEEDS_JUSTIFIED_APPROVAL
    assert r.ratio < 0.8 and r.this_event_eur == pytest.approx(planned_share(ev(), S))  # numbers still computed


def test_other_guests_have_no_forced_reason():
    inv = Invitation("i1", "e1", "g1", St.INVITED)
    assert light_for_invitation(guest(), ev(), inv, [], S).forced_reason is None


def test_public_office_holder_is_blocked_with_the_hard_block():
    inv = Invitation("i1", "e1", "g1", St.INVITED)
    hard = dataclasses.replace(S, hard_block=True)
    assert light_for_invitation(guest(holds_public_office=True), ev(), inv, [], hard).action == Action.BLOCKED
