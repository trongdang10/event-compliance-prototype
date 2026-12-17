"""Status quo vs. system (R5b): replay a year's events with fair suggestions and compare.

The replay treats the year's events as being planned again: every event keeps its real number of
invitations per tier, but the guests are picked with `suggest` (R5) in date order, each pick
seeing the picks made before it. Picks are REGISTERED invitations to PLANNED events, so they
reserve budget (R1) and later suggestions take that budget into account.
"""
from __future__ import annotations

import dataclasses
import math
import statistics
from collections import Counter
from dataclasses import dataclass

from .costs import planned_cost
from .fairness import suggest
from .ledger import build_ledger, event_entries
from .models import (Dataset, Event, EventStatus, Invitation, InvitationSource, InvitationStatus as St, Tier)
from .settings import limit_for, tolerance_for


def gini(values: list[int]) -> float:
    """Gini coefficient: 0 when everyone has the same; defined as 0 for an empty or all-zero list."""
    total = sum(values)
    if not values or total == 0:
        return 0.0
    ordered = sorted(values)
    n = len(ordered)
    weighted = sum((2 * rank - n - 1) * v for rank, v in enumerate(ordered, start=1))
    return weighted / (n * total)


def coefficient_of_variation(values: list[int]) -> float:
    """Population standard deviation divided by the mean; 0 when the mean is 0."""
    if not values:
        return 0.0
    mean = statistics.fmean(values)
    return statistics.pstdev(values) / mean if mean else 0.0


def top_decile_share(values: list[int]) -> float:
    """Share of the total held by the top ceil(10%) of values."""
    total = sum(values)
    if not values or total == 0:
        return 0.0
    top = sorted(values, reverse=True)[:math.ceil(len(values) * 0.1)]
    return sum(top) / total


@dataclass(frozen=True)
class TierMetrics:
    tier: Tier
    cv: float
    gini: float
    top10_share: float
    over_limit: int


def _as_planned(e: Event) -> Event:
    return dataclasses.replace(e, status=EventStatus.PLANNED, actual_fixed_costs_eur=None,
                               actual_per_head_variable_eur=None)


def replay_fair(ds: Dataset, year: int) -> list[Invitation]:
    """Fair picks for every event of `year`, with the same number of invitations per tier."""
    events_of_year = sorted((e for e in ds.events if e.date.year == year), key=lambda e: (e.date, e.id))
    real_by_event: dict[str, list[Invitation]] = {}
    history: list[Invitation] = []
    year_of = {e.id: e.date.year for e in ds.events}
    for i in ds.invitations:
        if year_of.get(i.event_id) == year:
            real_by_event.setdefault(i.event_id, []).append(i)
        elif year_of.get(i.event_id, year) < year:
            history.append(i)  # real history before `year` stays; `year` and later is replaced

    events = [_as_planned(e) if e.date.year == year else e for e in ds.events if e.date.year <= year]
    by_id = {e.id: e for e in events}
    ledger = build_ledger(events, history, ds.settings)  # extended event by event below
    simulated: list[Invitation] = []
    for real_event in events_of_year:
        real = real_by_event.get(real_event.id, [])
        if not real:
            continue
        event = by_id[real_event.id]
        tier_counts = Counter(ds.guest(i.guest_id).tier for i in real)
        travel = statistics.fmean(i.planned_individual_eur for i in real)
        view = dataclasses.replace(ds, events=events, invitations=history + simulated)
        picks = [Invitation(f"sim-{event.id}-{c.guest.id}", event.id, c.guest.id, St.REGISTERED,
                            planned_individual_eur=travel, source=InvitationSource.SUGGESTION,
                            light_at_invite=c.light, was_registered=True)
                 for c in suggest(event, dict(tier_counts), view, as_of=event.date, ledger=ledger)]
        simulated.extend(picks)
        ledger.extend(event_entries(event, picks, ds.settings))
    return simulated


def _metrics(ds: Dataset, invitations: list[Invitation], events: dict[str, Event]) -> list[TierMetrics]:
    counts: Counter[str] = Counter()
    cost: Counter[str] = Counter()
    for i in invitations:
        counts[i.guest_id] += 1
        if i.status != St.DECLINED:
            cost[i.guest_id] += planned_cost(events[i.event_id], i, ds.settings)
    result = []
    for tier in Tier:
        guests = [g for g in ds.guests if g.tier == tier]
        values = [counts[g.id] for g in guests]
        over = sum(cost[g.id] > limit_for(g, ds.settings) * (1 + tolerance_for(g, ds.settings)) for g in guests)
        result.append(TierMetrics(tier, coefficient_of_variation(values), gini(values), top_decile_share(values), over))
    return result


def compare(ds: Dataset, year: int) -> dict[str, list[TierMetrics]]:
    """Per-tier fairness metrics for the real invitations of `year` and for the fair replay.

    `over_limit` counts guests whose summed planned cost over the year's invitations (any status
    except DECLINED) exceeds limit * (1 + tolerance); both sides use the same method.
    """
    return fairness_report(ds, year).metrics


def _distribution(ds: Dataset, invitations: list[Invitation]) -> dict[Tier, dict[int, int]]:
    """Per tier: number of invitations -> number of guests with that many (zero included)."""
    counts = Counter(i.guest_id for i in invitations)
    return {tier: dict(Counter(counts[g.id] for g in ds.guests if g.tier == tier)) for tier in Tier}


@dataclass(frozen=True)
class FairnessReport:
    metrics: dict[str, list[TierMetrics]]               # "status_quo" / "system" -> per tier
    distribution: dict[str, dict[Tier, dict[int, int]]]  # "status_quo" / "system" -> tier -> count -> guests


def fairness_report(ds: Dataset, year: int) -> FairnessReport:
    """`compare`'s metrics plus the distribution of invitations per guest (dashboard chart), from
    one replay."""
    events = {e.id: e for e in ds.events}
    sides = {"status_quo": [i for i in ds.invitations if events[i.event_id].date.year == year],
             "system": replay_fair(ds, year)}
    return FairnessReport({k: _metrics(ds, v, events) for k, v in sides.items()},
                          {k: _distribution(ds, v) for k, v in sides.items()})
