"""Computed ledger (R1) and budget used per guest and calendar year.

The ledger is never stored: it is derived from events and invitations on every call, so it
cannot drift away from them and every number traces back to an entry.
"""
from __future__ import annotations

from .categories import actual_parts, counted_total, planned_parts, share_by_category
from .costs import planned_cost, planned_share
from .models import (Basis, EntryKind, Event, EventStatus, Invitation, InvitationStatus as St,
                     LedgerEntry)
from .settings import Settings


def allocation_count(invs: list[Invitation], method: str) -> int:
    """How many people the fixed costs are split among after the event."""
    if method == "attendees":
        counted = {St.ATTENDED}
    elif method == "registered":
        counted = {St.ATTENDED, St.NO_SHOW, St.REGISTERED}
    else:
        raise ValueError(f"unknown allocation method: {method}")
    return sum(1 for i in invs if i.status in counted)


def split_settings(event: Event, s: Settings) -> tuple[str, bool]:
    """(allocation method, count individual costs) that apply to the event after it was held.

    A settled event keeps the split it was settled with (D17), if it was stamped."""
    method, count_individual = s.allocation_method, s.count_individual_costs
    if event.status == EventStatus.SETTLED:
        if event.settled_allocation_method is not None:
            method = event.settled_allocation_method
        if event.settled_count_individual_costs is not None:
            count_individual = event.settled_count_individual_costs
    return method, count_individual


def _entry(inv: Invitation, event: Event, kind: EntryKind, amount: float, basis: Basis) -> LedgerEntry:
    return LedgerEntry(inv.guest_id, event.id, event.date.year, kind, amount, basis)


def event_entries(event: Event, invs: list[Invitation], s: Settings) -> list[LedgerEntry]:
    entries: list[LedgerEntry] = []
    if event.status == EventStatus.PLANNED:
        registered = [i for i in invs if i.status == St.REGISTERED]
        share = planned_share(event, s) if registered else 0.0
        for i in registered:
            entries.append(_entry(i, event, EntryKind.SHARE, share, Basis.RESERVED))
            if i.receives_gift:
                entries.append(_entry(i, event, EntryKind.GIFT, event.gift_value_eur, Basis.RESERVED))
            if s.count_individual_costs and i.planned_individual_eur > 0:
                entries.append(_entry(i, event, EntryKind.INDIVIDUAL, i.planned_individual_eur, Basis.RESERVED))
        return entries

    settled = event.status == EventStatus.SETTLED
    basis = Basis.SETTLED if settled else Basis.PROVISIONAL
    method, count_individual = split_settings(event, s)
    count = allocation_count(invs, method)
    if count == 0:  # nobody received a benefit
        return []
    fixed, per_head = actual_parts(event) if settled else planned_parts(event)
    share = counted_total(share_by_category(fixed, per_head, count), s)
    for i in invs:
        if i.status != St.ATTENDED:
            continue
        entries.append(_entry(i, event, EntryKind.SHARE, share, basis))
        if i.receives_gift:
            entries.append(_entry(i, event, EntryKind.GIFT, event.gift_value_eur, basis))
        if count_individual:
            individual = i.actual_individual_eur if i.actual_individual_eur is not None else i.planned_individual_eur
            if individual > 0:
                entries.append(_entry(i, event, EntryKind.INDIVIDUAL, individual, basis))
    return entries


def build_ledger(events: list[Event], invitations: list[Invitation], s: Settings) -> list[LedgerEntry]:
    by_event: dict[str, list[Invitation]] = {}
    seen: set[tuple[str, str]] = set()
    for i in invitations:
        key = (i.event_id, i.guest_id)
        if key in seen:
            raise ValueError(f"Duplicate invitation for guest {i.guest_id} and event {i.event_id}.")
        seen.add(key)
        by_event.setdefault(i.event_id, []).append(i)
    ledger: list[LedgerEntry] = []
    for e in events:
        ledger.extend(event_entries(e, by_event.get(e.id, []), s))
    return ledger


def used_budget(guest_id: str, year: int, ledger: list[LedgerEntry],
                exclude_event_id: str | None = None) -> float:
    return sum(x.amount_eur for x in ledger
               if x.guest_id == guest_id and x.year == year and x.event_id != exclude_event_id)


def gift_total(guest_id: str, year: int, ledger: list[LedgerEntry], exclude_event_id: str | None = None) -> float:
    """Gifts (GIFT entries only) the guest received or has reserved in the calendar year."""
    return sum(x.amount_eur for x in ledger
               if x.guest_id == guest_id and x.year == year and x.kind == EntryKind.GIFT
               and x.event_id != exclude_event_id)


def pending_reference(guest_id: str, year: int, events: list[Event], invitations: list[Invitation],
                      s: Settings) -> float:
    """'If all invitations are accepted' number: INVITED guests to PLANNED events in `year`."""
    planned = {e.id: e for e in events if e.status == EventStatus.PLANNED and e.date.year == year}
    return sum(planned_cost(planned[i.event_id], i, s) for i in invitations
               if i.guest_id == guest_id and i.status == St.INVITED and i.event_id in planned)
