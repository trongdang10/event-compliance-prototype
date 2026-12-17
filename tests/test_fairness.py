import dataclasses
import datetime
import inspect

import pytest

from eventcomp.fairness import (Candidate, eligible_pool, invitation_count_12m, rank_candidates,
                                suggest)
from eventcomp.ledger import build_ledger
from eventcomp.models import (Basis, Dataset, EntryKind, Event, EventFormat, EventStatus, Guest,
                              Invitation, InvitationStatus as St, LedgerEntry, Light, Organisation,
                              OrgType, Tier)
from eventcomp.settings import default_settings

S = default_settings()
AS_OF = datetime.date(2026, 11, 30)


def ev(**kw) -> Event:
    base = dict(id="e1", title="Forum", date=datetime.date(2026, 12, 10), city="Hannover",
                macro_region="North", host_organisation_id="host", topic="digital",
                format=EventFormat.REGIONAL, planned_invites=100, fixed_costs_eur=6000.0,
                per_head_variable_eur=40.0, gift_value_eur=25.0)
    base.update(kw)
    return Event(**base)


def guest(id, org="other", region="South", tier=Tier.EMPLOYEE, interests=(), name=None) -> Guest:
    return Guest(id, name or id, f"{id}@x.de", org, tier, region, tuple(interests))


def past_event(id, days_before, status=EventStatus.SETTLED):
    return ev(id=id, date=AS_OF - datetime.timedelta(days=days_before), status=status,
              actual_fixed_costs_eur=0.0, actual_per_head_variable_eur=0.0, gift_value_eur=0.0)


def invited(guest_id, event_id, status=St.INVITED):
    return Invitation(f"i-{event_id}-{guest_id}", event_id, guest_id, status)


def test_regional_pool_includes_host_bank_from_other_region_and_same_region_guests():
    e = ev()  # Hannover (North), host bank is in Bavaria (South)
    guests = [guest("host1", org="host", region="South"), guest("north1", region="North"),
              guest("south1", region="South"), guest("east1", region="East")]
    assert {g.id for g in eligible_pool(e, guests, set())} == {"host1", "north1"}


def test_national_pool_ignores_region():
    guests = [guest("a", region="South"), guest("b", region="East")]
    assert len(eligible_pool(ev(format=EventFormat.NATIONAL), guests, set())) == 2


def test_topic_filter():
    guests = [guest("a", region="North", interests=["digital"]), guest("b", region="North", interests=["esg"])]
    assert [g.id for g in eligible_pool(ev(), guests, set(), topic_filter=True)] == ["a"]
    assert len(eligible_pool(ev(), guests, set(), topic_filter=False)) == 2


def test_already_invited_excluded():
    guests = [guest("a", region="North"), guest("b", region="North")]
    assert [g.id for g in eligible_pool(ev(), guests, {"a"})] == ["b"]


def test_count_window_is_365_days_inclusive_of_as_of():
    events = [past_event("old", 365), past_event("in1", 364), past_event("today", 0)]
    invs = [invited("g", "old"), invited("g", "in1", St.DECLINED), invited("g", "today"),
            invited("other", "in1")]
    assert invitation_count_12m("g", AS_OF, events, invs) == 2  # any status counts, 365-day-old excluded


def test_count_includes_invitations_already_sent_for_upcoming_events():
    soon = ev(id="soon", date=AS_OF + datetime.timedelta(days=10))
    far = ev(id="far", date=AS_OF + datetime.timedelta(days=500))
    assert invitation_count_12m("g", AS_OF, [soon, far], [invited("g", "soon"), invited("g", "far")]) == 2


def test_rank_fewest_invitations_first_then_most_budget_left():
    e = ev()
    guests = [guest("busy", region="North"), guest("spent", region="North"),
              guest("fresh", region="North", name="zed"), guest("fresh2", region="North", name="amy")]
    events = [past_event("p1", 30), past_event("p2", 60)]
    invs = [invited("busy", "p1"), invited("busy", "p2"), invited("spent", "p1")]
    ledger = [LedgerEntry("spent", "p1", 2026, EntryKind.SHARE, 20.0, Basis.SETTLED)]
    ranked = rank_candidates(e, guests, events + [e], invs, ledger, S, AS_OF)
    # 0 invitations: fresh & fresh2 tie on budget -> name order (amy, zed); then spent (1), then busy (2)
    assert [c.guest.id for c in ranked] == ["fresh2", "fresh", "spent", "busy"]
    assert ranked[0].invitations_12m == 0 and ranked[-1].invitations_12m == 2


def test_budget_left_breaks_ties():
    e = ev()
    guests = [guest("a", region="North"), guest("b", region="North")]
    ledger = [LedgerEntry("a", "x", 2026, EntryKind.SHARE, 40.0, Basis.SETTLED)]
    ranked = rank_candidates(e, guests, [e], [], ledger, S, AS_OF)
    assert [c.guest.id for c in ranked] == ["b", "a"]
    assert ranked[1].remaining_pct == pytest.approx(0.8)


def test_red_guests_go_last_even_with_zero_invitations():
    e = ev()
    guests = [guest("red", region="North"), guest("ok", region="North")]
    ledger = [LedgerEntry("red", "x", 2026, EntryKind.SHARE, 190.0, Basis.SETTLED)]
    invs = [invited("ok", "p1")]
    ranked = rank_candidates(e, guests, [e, past_event("p1", 10)], invs, ledger, S, AS_OF)
    assert [c.guest.id for c in ranked] == ["ok", "red"]
    assert ranked[1].light == Light.RED and isinstance(ranked[1], Candidate)


def dataset(guests, events, invitations):
    org = Organisation("host", "Regionalbank Test eG", OrgType.BANK, "Munich", "Bavaria", "South")
    return Dataset([org], guests, events, invitations, [], [], S)


def test_suggest_respects_tier_counts():
    e = ev()
    guests = ([guest(f"emp{n}", region="North", name=f"emp{n}") for n in range(5)]
              + [guest(f"board{n}", region="North", tier=Tier.BOARD, name=f"board{n}") for n in range(3)]
              + [guest("mgr", region="North", tier=Tier.MANAGER)])
    ds = dataset(guests, [e], [])
    result = suggest(e, {Tier.BOARD: 1, Tier.EMPLOYEE: 3}, ds, AS_OF)
    assert [c.guest.id for c in result] == ["emp0", "emp1", "emp2", "board0"]  # Tier order, N per tier


def test_suggest_excludes_guests_already_invited_to_the_event():
    e = ev()
    guests = [guest("a", region="North"), guest("b", region="North")]
    ds = dataset(guests, [e], [invited("a", "e1")])
    assert [c.guest.id for c in suggest(e, {Tier.EMPLOYEE: 2}, ds, AS_OF)] == ["b"]


def test_suggest_uses_a_given_ledger_instead_of_building_one():
    # the dataset alone has no spend; the given ledger makes "a" RED, so "b" comes first
    e = ev()
    guests = [guest("a", region="North"), guest("b", region="North")]
    ds = dataset(guests, [e], [invited("b", "p1")])
    ledger = [LedgerEntry("a", "x", 2026, EntryKind.SHARE, 190.0, Basis.SETTLED)]
    assert [c.guest.id for c in suggest(e, {Tier.EMPLOYEE: 2}, ds, AS_OF)] == ["a", "b"]
    result = suggest(e, {Tier.EMPLOYEE: 2}, ds, AS_OF, ledger=ledger)
    assert [c.guest.id for c in result] == ["b", "a"] and result[1].light == Light.RED


def test_guest_selection_takes_no_sales_data():
    """R18: the guest model and the fair suggestion know nothing about sales (section 299 StGB)."""
    words = ("sales", "volume", "revenue", "turnover", "commission")
    fields = [f.name for cls in (Guest, Invitation, Event) for f in dataclasses.fields(cls)]
    params = [p for fn in (suggest, rank_candidates, eligible_pool) for p in inspect.signature(fn).parameters]
    assert not [n for n in fields + params if any(w in n.lower() for w in words)]
