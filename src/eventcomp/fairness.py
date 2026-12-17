"""Fair guest suggestions (R5, R7): eligible pool, ranking by invitations in the last 12 months."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from .ledger import build_ledger
from .lights import light_for_invitation
from .models import (Dataset, Event, EventFormat, Guest, Invitation, InvitationStatus, LedgerEntry,
                     Light, Tier)
from .settings import Settings


def eligible_pool(event: Event, guests: list[Guest], already_invited: set[str],
                  topic_filter: bool = False) -> list[Guest]:
    pool = []
    for g in guests:
        if g.id in already_invited:
            continue
        if event.format == EventFormat.REGIONAL and not (
                g.organisation_id == event.host_organisation_id or g.macro_region == event.macro_region):
            continue
        if topic_filter and event.topic not in g.interests:
            continue
        pool.append(g)
    return pool


def invitation_counts_12m(as_of: date, events: list[Event], invitations: list[Invitation]) -> dict[str, int]:
    start = as_of - timedelta(days=365)  # exclusive; no upper bound, so invitations already sent
    in_window = {e.id for e in events if e.date > start}  # for upcoming events count as well
    counts: dict[str, int] = defaultdict(int)
    for i in invitations:
        if i.event_id in in_window:
            counts[i.guest_id] += 1
    return counts


def invitation_count_12m(guest_id: str, as_of: date, events: list[Event],
                         invitations: list[Invitation]) -> int:
    """Invitations of any status to events dated after as_of - 365 days (upcoming events included)."""
    return invitation_counts_12m(as_of, events, [i for i in invitations if i.guest_id == guest_id]).get(guest_id, 0)


@dataclass(frozen=True)
class Candidate:
    guest: Guest
    invitations_12m: int
    used_eur: float
    limit_eur: float
    light: Light

    @property
    def remaining_pct(self) -> float:
        return 1 - self.used_eur / self.limit_eur if self.limit_eur > 0 else float("-inf")


def rank_candidates(event: Event, pool: list[Guest], events: list[Event], invitations: list[Invitation],
                    ledger: list[LedgerEntry], s: Settings, as_of: date) -> list[Candidate]:
    counts = invitation_counts_12m(as_of, events, invitations)
    ledger_by_guest: dict[str, list[LedgerEntry]] = defaultdict(list)
    for entry in ledger:
        ledger_by_guest[entry.guest_id].append(entry)
    candidates = []
    for g in pool:
        hypothetical = Invitation(f"hyp-{event.id}-{g.id}", event.id, g.id, InvitationStatus.INVITED,
                                  receives_gift=True)
        r = light_for_invitation(g, event, hypothetical, ledger_by_guest.get(g.id, []), s)
        candidates.append(Candidate(g, counts.get(g.id, 0), r.used_eur, r.limit_eur, r.light))
    candidates.sort(key=lambda c: (c.light == Light.RED, c.invitations_12m, -c.remaining_pct, c.guest.name))
    return candidates


def suggest(event: Event, tier_counts: dict[Tier, int], dataset: Dataset, as_of: date,
            topic_filter: bool = False, ledger: list[LedgerEntry] | None = None) -> list[Candidate]:
    """Top N candidates per tier, concatenated in Tier order.

    `ledger` defaults to the dataset's ledger; a caller that already has it (e.g. the R5b
    replay, which extends it event by event) can pass it to avoid rebuilding it.
    """
    already = {i.guest_id for i in dataset.invitations if i.event_id == event.id}
    pool = eligible_pool(event, dataset.guests, already, topic_filter)
    if ledger is None:
        ledger = build_ledger(dataset.events, dataset.invitations, dataset.settings)
    result: list[Candidate] = []
    for tier in Tier:
        n = tier_counts.get(tier, 0)
        if n <= 0:
            continue
        tier_pool = [g for g in pool if g.tier == tier]
        ranked = rank_candidates(event, tier_pool, dataset.events, dataset.invitations, ledger,
                                 dataset.settings, as_of)
        result.extend(ranked[:n])
    return result
