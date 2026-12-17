"""Configurable settings, defaults, validation and per-guest limit lookup."""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Literal

from .models import CostCategory, Guest, Tier, TierPolicy


def _default_policies() -> dict[Tier, TierPolicy]:
    limits = {Tier.EMPLOYEE: 200.0, Tier.TEAM_LEAD: 300.0, Tier.MANAGER: 500.0, Tier.BOARD: 800.0}
    return {t: TierPolicy(t, v, 0.10) for t, v in limits.items()}


PRESETS: dict[str, dict[Tier, float]] = {
    "default": {Tier.EMPLOYEE: 200.0, Tier.TEAM_LEAD: 300.0, Tier.MANAGER: 500.0, Tier.BOARD: 800.0},
    "ris_what_if": {t: 100.0 for t in Tier},
}
PRESET_LABELS = {"default": "Assumed Muster Invest policy (200 / 300 / 500 / 800 €)",
                 "ris_what_if": "What-if: EU Retail Investment Strategy (100 € per year)",
                 "custom": "Custom limits"}


@dataclass(frozen=True)
class BankLimit:
    """A limit set by a partner bank for its own staff; tier None applies to all tiers."""
    organisation_id: str
    tier: Tier | None
    annual_limit_eur: float


@dataclass(frozen=True)
class Settings:
    tier_policies: dict[Tier, TierPolicy] = field(default_factory=_default_policies)
    yellow_from: float = 0.80
    allocation_method: Literal["attendees", "registered"] = "attendees"
    attendance_rate_large: float = 0.70
    attendance_rate_small: float = 0.90
    small_event_threshold: int = 10
    count_individual_costs: bool = True
    hard_block: bool = False
    counted_categories: tuple[CostCategory, ...] = tuple(CostCategory)
    gift_tax_threshold_eur: float = 50.0
    hospitality_cap_per_person_eur: float = 60.0
    apply_37b: bool = True
    flat_tax_rate: float = 0.30
    bank_limits: tuple[BankLimit, ...] = ()


def default_settings() -> Settings:
    return Settings(tier_policies=_default_policies())


def validate_settings(s: Settings) -> list[str]:
    """Return human-readable problems; an empty list means the settings are valid."""
    errors: list[str] = []
    if not 0 < s.yellow_from < 1:
        errors.append("Yellow threshold must be greater than 0 and less than 1.")
    for tier, p in s.tier_policies.items():
        if p.annual_limit_eur <= 0:
            errors.append(f"{tier.label}: annual limit must be greater than 0.")
        if p.tolerance_pct < 0:
            errors.append(f"{tier.label}: tolerance must not be negative.")
    for name, rate in (("large", s.attendance_rate_large), ("small", s.attendance_rate_small)):
        if not 0 < rate <= 1:
            errors.append(f"Attendance rate for {name} events must be greater than 0 and at most 1.")
    if s.small_event_threshold < 1:
        errors.append("Small-event threshold must be at least 1.")
    if s.allocation_method not in ("attendees", "registered"):
        errors.append("Allocation method must be 'attendees' or 'registered'.")
    if not s.counted_categories:
        errors.append("Count at least one cost category toward the limit.")
    if s.gift_tax_threshold_eur <= 0:
        errors.append("Gift threshold must be greater than 0.")
    if s.hospitality_cap_per_person_eur <= 0:
        errors.append("Hospitality cap must be greater than 0.")
    if not 0 <= s.flat_tax_rate <= 1:
        errors.append("Flat-rate tax must be between 0 and 1.")
    seen: set[tuple[str, Tier | None]] = set()
    for b in s.bank_limits:
        if b.annual_limit_eur <= 0:
            errors.append(f"Bank limit for {b.organisation_id}: the limit must be greater than 0.")
        key = (b.organisation_id, b.tier)
        if key in seen:
            errors.append(f"Bank limit for {b.organisation_id} ({b.tier.label if b.tier else 'all tiers'}) is set twice.")
        seen.add(key)
    return errors


def apply_preset(s: Settings, name: str) -> Settings:
    """Set every tier's limit from the named preset and keep the tolerances (KeyError if unknown)."""
    limits = PRESETS[name]
    policies = {t: dataclasses.replace(p, annual_limit_eur=limits[t]) for t, p in s.tier_policies.items()}
    return dataclasses.replace(s, tier_policies=policies)


def matching_preset(s: Settings) -> str:
    """The preset whose limits equal the tier limits, else "custom". Derived, never stored."""
    current = {t: p.annual_limit_eur for t, p in s.tier_policies.items()}
    return next((name for name, limits in PRESETS.items() if limits == current), "custom")


def bank_limit_for(guest: Guest, s: Settings) -> BankLimit | None:
    """The guest's bank limit; one for the organisation and tier beats one for all tiers."""
    mine = [b for b in s.bank_limits if b.organisation_id == guest.organisation_id]
    return next((b for b in mine if b.tier == guest.tier), next((b for b in mine if b.tier is None), None))


def limit_for(guest: Guest, s: Settings) -> float:
    if guest.limit_override is not None:
        return guest.limit_override
    return s.tier_policies[guest.tier].annual_limit_eur


def tolerance_for(guest: Guest, s: Settings) -> float:
    return s.tier_policies[guest.tier].tolerance_pct
