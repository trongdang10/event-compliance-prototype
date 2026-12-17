"""Post-event check (R4): check-in, invoice and retroactive breaches. All functions are pure."""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from datetime import datetime

from .categories import Parts
from .lights import light_for_total
from .ledger import used_budget
from .models import (CostCategory, Event, EventStatus, Guest, Invitation, InvitationSource, InvitationStatus as St,
                     LedgerEntry, Light)
from .settings import Settings


@dataclass(frozen=True)
class CheckinResult:
    event: Event
    invitations: list[Invitation]
    not_invited_guest_ids: list[str]
    declined_but_attended: list[str]
    removed_walk_in_ids: list[str] = dataclasses.field(default_factory=list)


def _walk_in_id(event_id: str, guest_id: str) -> str:
    return f"walkin-{event_id}-{guest_id}"


def apply_checkin(event: Event, invs: list[Invitation], attended_guest_ids: set[str]) -> CheckinResult:
    """Mark attendance from a check-in list and move the event to HELD.

    - Anyone on the list who has an invitation becomes ATTENDED, including a guest who had
      DECLINED (they are charged and counted in the split; `declined_but_attended` lists them).
    - Anyone not on the list becomes NO_SHOW only if they had registered (`was_registered`);
      a guest who was merely invited stays INVITED; a DECLINED guest stays DECLINED.
    - Guests on the list without any invitation are returned in `not_invited_guest_ids`.

    Each invitation keeps its status from before the first check-in (`status_before_checkin`), so
    the result depends only on the list: importing the same file twice gives the same event and
    invitations, and a corrected list restores a guest listed by mistake (a declined guest goes
    back to DECLINED). A walk-in who is no longer on the list is returned in `removed_walk_in_ids`.
    """
    if event.status == EventStatus.SETTLED:
        raise ValueError("The event is already settled; a check-in can no longer be applied.")
    updated: list[Invitation] = []
    removed: list[str] = []
    declined_but_attended: list[str] = []
    for i in invs:
        present = i.guest_id in attended_guest_ids
        if i.id == _walk_in_id(event.id, i.guest_id):
            if present:
                updated.append(i)
            else:
                removed.append(i.id)
            continue
        before = i.status_before_checkin if i.status_before_checkin is not None else i.status
        if present:
            if before == St.DECLINED:
                declined_but_attended.append(i.guest_id)
            status = St.ATTENDED
        elif before == St.DECLINED:
            status = St.DECLINED
        else:
            status = St.NO_SHOW if i.was_registered else St.INVITED
        updated.append(dataclasses.replace(i, status=status, status_before_checkin=before))
    invited_ids = {i.guest_id for i in updated}
    return CheckinResult(dataclasses.replace(event, status=EventStatus.HELD), updated,
                         sorted(attended_guest_ids - invited_ids), sorted(declined_but_attended), removed)


def add_walk_in(event: Event, guest_id: str, now: datetime) -> Invitation:
    """Record a guest who attended without any invitation (shown by `not_invited_guest_ids`).

    Allowed once the event is HELD or SETTLED; on a settled event the ledger charges the
    walk-in with the actual costs.
    """
    if event.status == EventStatus.PLANNED:
        raise ValueError("A walk-in can only be added after the check-in.")
    return Invitation(_walk_in_id(event.id, guest_id), event.id, guest_id, St.ATTENDED,
                      source=InvitationSource.MANUAL, created_at=now)


def apply_invoice(event: Event, invs: list[Invitation], actual_fixed_eur: float,
                  actual_variable_eur: float, actual_individual_by_guest: dict[str, float] | None, *,
                  settings: Settings, fixed_by_category: Parts | None = None,
                  per_head_by_category: Parts | None = None) -> tuple[Event, list[Invitation]]:
    """Record actual costs and move the event to SETTLED.

    The allocation method and the individual-costs setting in force are stamped on the event, so
    its numbers stay final when the settings change later (decision D17).

    `actual_individual_by_guest` is None when the invoice has no individual-cost data: every
    invitation keeps its existing `actual_individual_eur`, or its planned amount if there is no
    actual yet. A dict is the whole truth about individual costs: guests not listed get 0.0, so
    a corrected invoice that drops a guest removes the earlier charge. Listed guests without an
    invitation raise ValueError.

    `fixed_by_category` and `per_head_by_category` come from an invoice with category rows and are
    stored as the invoiced categories; None leaves them unset, so the actual totals are split like
    the planned costs.
    """
    if event.status == EventStatus.PLANNED:
        raise ValueError("Import the check-in list before the invoice: the event has not been held yet.")
    individual = actual_individual_by_guest
    if actual_fixed_eur < 0 or actual_variable_eur < 0 or (
            individual is not None and any(v < 0 for v in individual.values())):
        raise ValueError("Actual costs must not be negative.")
    if individual is not None:
        unknown = sorted(set(individual) - {i.guest_id for i in invs})
        if unknown:
            raise ValueError(f"Individual costs listed for guests without an invitation: {', '.join(unknown)}")
    settled = dataclasses.replace(event, status=EventStatus.SETTLED, actual_fixed_costs_eur=actual_fixed_eur,
                                  actual_per_head_variable_eur=actual_variable_eur,
                                  settled_allocation_method=settings.allocation_method,
                                  settled_count_individual_costs=settings.count_individual_costs)
    # A corrected invoice replaces the categories of an earlier one, so unset them without category data.
    invoiced = fixed_by_category is not None and per_head_by_category is not None
    settled = dataclasses.replace(
        settled,
        actual_fixed_hospitality_eur=fixed_by_category[CostCategory.HOSPITALITY] if invoiced else None,
        actual_fixed_side_program_eur=fixed_by_category[CostCategory.SIDE_PROGRAM] if invoiced else None,
        actual_per_head_side_program_eur=per_head_by_category[CostCategory.SIDE_PROGRAM] if invoiced else None)
    if individual is None:
        updated = [dataclasses.replace(i, actual_individual_eur=(
            i.actual_individual_eur if i.actual_individual_eur is not None else i.planned_individual_eur))
            for i in invs]
    else:
        updated = [dataclasses.replace(i, actual_individual_eur=individual.get(i.guest_id, 0.0)) for i in invs]
    return settled, updated


@dataclass(frozen=True)
class Breach:
    guest_id: str
    event_id: str
    light_before: Light
    light_after: Light
    used_before: float
    used_after: float


def retroactive_breaches(event_id: str, year: int, guests: list[Guest], ledger_before: list[LedgerEntry],
                         ledger_after: list[LedgerEntry], s: Settings) -> list[Breach]:
    """Guests charged for the event whose yearly light became ORANGE/RED and worse than before."""
    charged = {x.guest_id for x in ledger_after if x.event_id == event_id}
    breaches = []
    for g in guests:
        if g.id not in charged:
            continue
        before = light_for_total(g, year, ledger_before, s)
        after = light_for_total(g, year, ledger_after, s)
        if after in (Light.ORANGE, Light.RED) and after.rank > before.rank:
            breaches.append(Breach(g.id, event_id, before, after,
                                   used_budget(g.id, year, ledger_before),
                                   used_budget(g.id, year, ledger_after)))
    return breaches
