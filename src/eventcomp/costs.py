"""Planned costs per guest (R2) and the small-event warning (R7)."""
from __future__ import annotations

from dataclasses import dataclass

from .categories import Parts, counted_total, planned_parts, share_by_category
from .models import Event, Invitation
from .settings import Settings


class InvalidEventError(ValueError):
    """Raised when an event's inputs make a cost calculation meaningless."""


def validate_event(event: Event) -> list[str]:
    errors: list[str] = []
    if event.planned_invites < 1:
        errors.append("Planned invites must be at least 1.")
    for label, value in (("Fixed costs", event.fixed_costs_eur),
                         ("Variable cost per head", event.per_head_variable_eur),
                         ("Gift value", event.gift_value_eur)):
        if value < 0:
            errors.append(f"{label} must not be negative.")
    if min(event.fixed_hospitality_eur, event.fixed_side_program_eur, event.per_head_side_program_eur) < 0:
        errors.append("Hospitality and side program parts must not be negative.")
    if event.fixed_hospitality_eur + event.fixed_side_program_eur > event.fixed_costs_eur:
        errors.append("The hospitality and side program parts of the fixed costs must not exceed the fixed costs.")
    if event.per_head_side_program_eur > event.per_head_variable_eur:
        errors.append("The side program part of the cost per head must not exceed the cost per head.")
    rate = event.expected_attendance_rate
    if rate is not None and not 0 < rate <= 1:
        errors.append("Expected attendance rate must be greater than 0 and at most 1.")
    return errors


def expected_attendance_rate(event: Event, s: Settings, history_rate: float | None = None) -> float:
    """Precedence: event override, then history, then the small/large default."""
    if event.expected_attendance_rate is not None:
        rate = event.expected_attendance_rate
    elif history_rate is not None:
        rate = history_rate
    elif event.planned_invites < s.small_event_threshold:
        rate = s.attendance_rate_small
    else:
        rate = s.attendance_rate_large
    if not 0 < rate <= 1:
        raise InvalidEventError(f"Expected attendance rate {rate} must be greater than 0 and at most 1.")
    return rate


def planned_share_by_category(event: Event, s: Settings, history_rate: float | None = None) -> Parts:
    """Planned cost per guest (without gift and individual costs), split by category."""
    errors = validate_event(event)
    if errors:
        raise InvalidEventError("; ".join(errors))
    rate = expected_attendance_rate(event, s, history_rate)
    fixed, per_head = planned_parts(event)
    return share_by_category(fixed, per_head, event.planned_invites * rate)


def planned_share(event: Event, s: Settings, history_rate: float | None = None) -> float:
    """Planned cost per guest of the counted categories (without gift and individual costs)."""
    return counted_total(planned_share_by_category(event, s, history_rate), s)


def planned_cost(event: Event, inv: Invitation, s: Settings, history_rate: float | None = None) -> float:
    cost = planned_share(event, s, history_rate)
    if inv.receives_gift:
        cost += event.gift_value_eur
    if s.count_individual_costs:
        cost += inv.planned_individual_eur
    return cost


@dataclass(frozen=True)
class SmallEventWarning:
    """Cost per guest who receives the gift (travel and hotel come on top)."""
    base_per_head: float              # all planned guests attend
    per_head_missing_1: float
    per_head_missing_2: float | None
    increase_pct_missing_1: float
    planned_per_guest: float          # the cost the lights use (expected attendance rate)


def small_event_warning(event: Event, s: Settings) -> SmallEventWarning | None:
    """Worst-case cost per guest if 1 or 2 guests are missing; None for large events.

    The gift is included in every figure, because it counts toward the guest's limit like the
    shared cost does (review decision 2026-12-01)."""
    n = event.planned_invites
    if n >= s.small_event_threshold:
        return None
    errors = validate_event(event)
    if errors:
        raise InvalidEventError("; ".join(errors))
    fixed_parts, per_head_parts = planned_parts(event)
    fixed = counted_total(fixed_parts, s)
    per_guest = counted_total(per_head_parts, s) + event.gift_value_eur
    planned = planned_share(event, s) + event.gift_value_eur
    base = fixed / n + per_guest
    if n <= 1:  # nobody would be left to share the costs
        return SmallEventWarning(base, float("inf"), None, float("inf"), planned)
    missing_1 = fixed / (n - 1) + per_guest
    missing_2 = fixed / (n - 2) + per_guest if n > 2 else None
    increase = (missing_1 - base) / base if base else 0.0
    return SmallEventWarning(base, missing_1, missing_2, increase, planned)
