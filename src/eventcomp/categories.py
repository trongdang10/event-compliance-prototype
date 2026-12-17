"""Cost categories (R8): splitting an event's costs into venue and content, hospitality and side program.

Only the categories in `Settings.counted_categories` count toward a guest's limit. Everything here
works on plain numbers, so the ledger, the cost calculation and the reports share one split.
"""
from __future__ import annotations

from .models import CostCategory, Event, EventStatus, Invitation, InvitationStatus
from .settings import Settings

Parts = dict[CostCategory, float]

_V, _H, _S = CostCategory.VENUE_CONTENT, CostCategory.HOSPITALITY, CostCategory.SIDE_PROGRAM


def _parts(venue: float, hospitality: float, side: float) -> Parts:
    return {_V: venue, _H: hospitality, _S: side}


def planned_parts(event: Event) -> tuple[Parts, Parts]:
    """(fixed parts, per-head parts) of the planned costs. Venue and content is the fixed remainder."""
    fixed = _parts(event.fixed_costs_eur - event.fixed_hospitality_eur - event.fixed_side_program_eur,
                   event.fixed_hospitality_eur, event.fixed_side_program_eur)
    per_head = _parts(0.0, event.per_head_variable_eur - event.per_head_side_program_eur,
                      event.per_head_side_program_eur)
    return fixed, per_head


def _actual_split(total: float, planned: Parts, invoiced: Parts | None, fallback: CostCategory) -> Parts:
    """Split an actual total: invoiced categories as given (missing ones are 0), else by planned proportion."""
    if invoiced is not None:
        return invoiced
    planned_total = sum(planned.values())
    if planned_total == 0:  # no proportions to follow
        return {c: (total if c == fallback else 0.0) for c in CostCategory}
    return {c: total * planned[c] / planned_total for c in CostCategory}


def actual_parts(event: Event) -> tuple[Parts, Parts]:
    """(fixed parts, per-head parts) of the invoiced costs of a settled event.

    The actual totals fall back to the planned ones. If any category amount was invoiced, the ones
    left empty count as 0 (R3); otherwise the actual total is split like the planned costs."""
    planned_fixed, planned_per_head = planned_parts(event)
    fixed_total = event.actual_fixed_costs_eur if event.actual_fixed_costs_eur is not None else event.fixed_costs_eur
    per_head_total = (event.actual_per_head_variable_eur if event.actual_per_head_variable_eur is not None
                      else event.per_head_variable_eur)
    fixed_hosp, fixed_side = event.actual_fixed_hospitality_eur, event.actual_fixed_side_program_eur
    per_head_side = event.actual_per_head_side_program_eur
    invoiced_fixed = invoiced_per_head = None
    if any(x is not None for x in (fixed_hosp, fixed_side, per_head_side)):
        hosp, side = fixed_hosp or 0.0, fixed_side or 0.0
        invoiced_fixed = _parts(fixed_total - hosp - side, hosp, side)
        side_ph = per_head_side or 0.0
        invoiced_per_head = _parts(0.0, per_head_total - side_ph, side_ph)
    return (_actual_split(fixed_total, planned_fixed, invoiced_fixed, _V),
            _actual_split(per_head_total, planned_per_head, invoiced_per_head, _H))


def share_by_category(fixed: Parts, per_head: Parts, divisor: float) -> Parts:
    """One person's share per category: the fixed part divided by `divisor` plus the per-head part."""
    return {c: fixed[c] / divisor + per_head[c] for c in CostCategory}


def parts_total(parts: Parts) -> float:
    """All categories added up, whether they count toward the limit or not."""
    return sum(parts.values())


def counted_total(amounts: Parts, s: Settings) -> float:
    return sum(amounts[c] for c in s.counted_categories)


def category_breakdown(event: Event, invs: list[Invitation], s: Settings) -> dict[str, Parts]:
    """Each guest's share by category, keyed by guest id; all categories, not filtered by the settings.

    Mirrors the ledger: registered guests at planned events, attended guests after the event."""
    # Imported here because costs and ledger import this module.
    from .costs import planned_share_by_category
    from .ledger import allocation_count, split_settings

    if event.status == EventStatus.PLANNED:
        registered = [i for i in invs if i.status == InvitationStatus.REGISTERED]
        if not registered:
            return {}
        share = planned_share_by_category(event, s)
        return {i.guest_id: dict(share) for i in registered}
    settled = event.status == EventStatus.SETTLED
    method, _ = split_settings(event, s)
    count = allocation_count(invs, method)
    if count == 0:
        return {}
    fixed, per_head = actual_parts(event) if settled else planned_parts(event)
    share = share_by_category(fixed, per_head, count)
    return {i.guest_id: dict(share) for i in invs if i.status == InvitationStatus.ATTENDED}
