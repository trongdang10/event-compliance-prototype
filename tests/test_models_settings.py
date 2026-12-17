import dataclasses

import pytest

from datetime import date

from eventcomp.models import (CostCategory, Event, EventFormat, EventPurpose, Guest, Invitation, InvitationStatus,
                              Light, Role, Tier, TierPolicy)
from eventcomp.regions import MACRO_REGIONS, macro_region_of
from eventcomp.settings import (BankLimit, apply_preset, bank_limit_for, default_settings, limit_for, matching_preset,
                                validate_settings)


def test_default_limits_match_spec():
    s = default_settings()
    assert {t: p.annual_limit_eur for t, p in s.tier_policies.items()} == {
        Tier.EMPLOYEE: 200.0, Tier.TEAM_LEAD: 300.0, Tier.MANAGER: 500.0, Tier.BOARD: 800.0}
    assert all(p.tolerance_pct == 0.10 for p in s.tier_policies.values())
    assert validate_settings(s) == []


def test_limit_override_wins():
    g = Guest("g1", "A", "a@x.de", "o1", Tier.EMPLOYEE, "North", limit_override=350.0)
    assert limit_for(g, default_settings()) == 350.0


@pytest.mark.parametrize("change", [
    {"yellow_from": 1.0}, {"yellow_from": 0.0}, {"attendance_rate_large": 0.0},
    {"attendance_rate_small": 1.2}, {"small_event_threshold": 0}])
def test_invalid_settings_are_reported(change):
    s = dataclasses.replace(default_settings(), **change)
    assert validate_settings(s) != []


def test_negative_tolerance_is_reported():
    s = default_settings()
    bad = dict(s.tier_policies)
    bad[Tier.BOARD] = TierPolicy(Tier.BOARD, 800.0, -0.1)
    assert validate_settings(dataclasses.replace(s, tier_policies=bad)) != []


def test_hamburg_and_lower_saxony_are_north():
    assert macro_region_of("Hamburg") == macro_region_of("Lower Saxony") == "North"
    assert sum(len(v) for v in MACRO_REGIONS.values()) == 16


def test_light_rank_orders_severity():
    assert [l.rank for l in (Light.GREEN, Light.YELLOW, Light.ORANGE, Light.RED)] == [0, 1, 2, 3]


@pytest.mark.parametrize("limit", [0.0, -50.0])
def test_non_positive_limit_is_reported(limit):
    s = default_settings()
    bad = dict(s.tier_policies)
    bad[Tier.EMPLOYEE] = TierPolicy(Tier.EMPLOYEE, limit, 0.10)
    assert validate_settings(dataclasses.replace(s, tier_policies=bad)) != []


def test_invalid_allocation_method_is_reported():
    assert validate_settings(dataclasses.replace(default_settings(), allocation_method="monthly")) != []


def test_registered_status_always_sets_was_registered():
    base = Invitation("i", "e", "g", InvitationStatus.INVITED)
    assert base.was_registered is False
    registered = dataclasses.replace(base, status=InvitationStatus.REGISTERED)
    assert registered.was_registered is True
    assert Invitation("i", "e", "g", InvitationStatus.REGISTERED).was_registered is True
    # the flag is a history: it survives later status changes
    assert dataclasses.replace(registered, status=InvitationStatus.DECLINED).was_registered is True


def test_no_show_status_also_sets_was_registered():
    # N3: only registered guests can be no-shows, so a NO_SHOW is always a registration
    assert Invitation("i", "e", "g", InvitationStatus.NO_SHOW).was_registered is True
    invited = Invitation("i", "e", "g", InvitationStatus.INVITED)
    assert dataclasses.replace(invited, status=InvitationStatus.NO_SHOW).was_registered is True


def test_tier_labels_name_bank_roles():
    assert [t.label for t in Tier] == ["Employee / Advisor", "Team or Department Lead", "Division Head", "Board Member"]


def test_new_fields_default_to_the_old_behaviour():
    g = Guest("g1", "A B", "a@bank-1.example", "bank-1", Tier.EMPLOYEE, "North")
    assert (g.is_securities_advisor, g.holds_public_office) == (False, False)
    e = Event("e1", "T", date(2026, 6, 1), "Kiel", "North", "bank-1", "esg", EventFormat.REGIONAL, 20, 1000.0, 30.0, 25.0)
    assert (e.purpose, e.created_by, e.fixed_hospitality_eur, e.fixed_side_program_eur, e.per_head_side_program_eur) == (
        EventPurpose.TRAINING, "", 0.0, 0.0, 0.0)
    assert (e.actual_fixed_hospitality_eur, e.actual_fixed_side_program_eur, e.actual_per_head_side_program_eur) == (None,) * 3
    assert Invitation("i1", "e1", "g1", InvitationStatus.INVITED).policy_confirmed is None


def test_default_settings_have_the_design_values():
    s = default_settings()
    assert s.counted_categories == (CostCategory.VENUE_CONTENT, CostCategory.HOSPITALITY, CostCategory.SIDE_PROGRAM)
    assert (s.gift_tax_threshold_eur, s.hospitality_cap_per_person_eur, s.apply_37b, s.flat_tax_rate) == (50.0, 60.0, True, 0.30)
    assert s.bank_limits == () and matching_preset(s) == "default" and validate_settings(s) == []


@pytest.mark.parametrize("change, message", [
    ({"counted_categories": ()}, "Count at least one cost category toward the limit."),
    ({"gift_tax_threshold_eur": 0.0}, "Gift threshold must be greater than 0."),
    ({"hospitality_cap_per_person_eur": -1.0}, "Hospitality cap must be greater than 0."),
    ({"flat_tax_rate": 1.5}, "Flat-rate tax must be between 0 and 1."),
    ({"bank_limits": (BankLimit("bank-1", None, 0.0),)}, "Bank limit for bank-1: the limit must be greater than 0."),
    ({"bank_limits": (BankLimit("bank-1", Tier.EMPLOYEE, 100.0), BankLimit("bank-1", Tier.EMPLOYEE, 120.0))},
     "Bank limit for bank-1 (Employee / Advisor) is set twice."),
    ({"bank_limits": (BankLimit("bank-1", None, 100.0), BankLimit("bank-1", None, 120.0))},
     "Bank limit for bank-1 (all tiers) is set twice."),
])
def test_invalid_new_settings_are_reported(change, message):
    assert message in validate_settings(dataclasses.replace(default_settings(), **change))


def test_bank_limit_for_prefers_the_tier_specific_limit():
    s = dataclasses.replace(default_settings(), bank_limits=(BankLimit("bank-1", None, 400.0), BankLimit("bank-1", Tier.TEAM_LEAD, 150.0)))
    lead = Guest("g1", "A", "a@bank-1.example", "bank-1", Tier.TEAM_LEAD, "North")
    assert bank_limit_for(lead, s).annual_limit_eur == 150.0
    assert bank_limit_for(dataclasses.replace(lead, tier=Tier.BOARD), s).annual_limit_eur == 400.0
    assert bank_limit_for(dataclasses.replace(lead, organisation_id="bank-2"), s) is None


def test_apply_preset_sets_limits_and_keeps_tolerances():
    s = apply_preset(default_settings(), "ris_what_if")
    assert {t: p.annual_limit_eur for t, p in s.tier_policies.items()} == {t: 100.0 for t in Tier}
    assert {p.tolerance_pct for p in s.tier_policies.values()} == {0.10} and matching_preset(s) == "ris_what_if"
    assert apply_preset(s, "default").tier_policies[Tier.BOARD].annual_limit_eur == 800.0
    with pytest.raises(KeyError):
        apply_preset(s, "nope")


def test_changed_limits_are_a_custom_preset():
    s = default_settings()
    policies = {**s.tier_policies, Tier.BOARD: dataclasses.replace(s.tier_policies[Tier.BOARD], annual_limit_eur=900.0)}
    assert matching_preset(dataclasses.replace(s, tier_policies=policies)) == "custom"


def test_role_labels():
    assert [r.label for r in Role] == ["Organiser", "Team Lead", "Compliance"]


def test_category_and_purpose_labels():
    assert [c.label for c in CostCategory] == ["Venue and content", "Hospitality", "Side program"]
    assert [p.label for p in EventPurpose] == ["Training", "Product information",
                                               "Mixed (professional part + side program)", "Leisure"]
