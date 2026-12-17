"""Traffic lights (R3) and the action each light requires."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from .costs import planned_cost
from .ledger import used_budget
from .models import Event, Guest, Invitation, LedgerEntry, Light
from .settings import Settings, limit_for, tolerance_for


class Action(StrEnum):
    ALLOW = "allow"
    WARN = "warn"
    NEEDS_APPROVAL = "needs_approval"                    # ORANGE: Team Lead and Compliance approve
    NEEDS_JUSTIFIED_APPROVAL = "needs_justified_approval"  # RED: the same, with a written justification
    BLOCKED = "blocked"


PUBLIC_OFFICE_REASON = "Public office holder: Compliance approval required"
EPSILON = 1e-9  # cent amounts that add up exactly in decimal can miss a boundary by float noise


def classify(ratio: float, tolerance: float, yellow_from: float) -> Light:
    """ratio < yellow_from GREEN; <= 1.0 YELLOW; <= 1 + tolerance ORANGE; above that RED.

    Boundaries are compared with a tolerance of EPSILON, so exactly 80% / 100% / 100% + tolerance
    stay on the lenient side even when float addition lands a hair away.
    """
    if ratio < yellow_from - EPSILON:
        return Light.GREEN
    if ratio <= 1.0 + EPSILON:
        return Light.YELLOW
    if ratio <= 1.0 + tolerance + EPSILON:
        return Light.ORANGE
    return Light.RED


def required_action(light: Light, s: Settings) -> Action:
    if light == Light.GREEN:
        return Action.ALLOW
    if light == Light.YELLOW:
        return Action.WARN
    if s.hard_block:
        return Action.BLOCKED
    return Action.NEEDS_APPROVAL if light == Light.ORANGE else Action.NEEDS_JUSTIFIED_APPROVAL


@dataclass(frozen=True)
class LightResult:
    light: Light
    used_eur: float
    this_event_eur: float
    limit_eur: float
    ratio: float
    action: Action
    forced_reason: str | None = None  # why the light does not follow the numbers (public office holders)


def _ratio(amount: float, limit: float) -> float:
    return amount / limit if limit > 0 else float("inf")


def light_for_invitation(guest: Guest, event: Event, inv: Invitation, ledger: list[LedgerEntry],
                         s: Settings) -> LightResult:
    """Light if `guest` is invited to `event`.

    Uses the budget of the event's own year. Entries of this same event are excluded so a guest
    who is already registered is not counted twice. A guest who holds a public office is always RED
    (R14); the amounts and the ratio are still computed.
    """
    used = used_budget(guest.id, event.date.year, ledger, exclude_event_id=event.id)
    this_event = planned_cost(event, inv, s)
    limit = limit_for(guest, s)
    ratio = _ratio(used + this_event, limit)
    if guest.holds_public_office:
        return LightResult(Light.RED, used, this_event, limit, ratio, required_action(Light.RED, s),
                           PUBLIC_OFFICE_REASON)
    light = classify(ratio, tolerance_for(guest, s), s.yellow_from)
    return LightResult(light, used, this_event, limit, ratio, required_action(light, s))


def light_for_total(guest: Guest, year: int, ledger: list[LedgerEntry], s: Settings) -> Light:
    ratio = _ratio(used_budget(guest.id, year, ledger), limit_for(guest, s))
    return classify(ratio, tolerance_for(guest, s), s.yellow_from)
