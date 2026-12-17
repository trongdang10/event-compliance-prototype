"""Domain enums and dataclasses. Pure data: no business rules live here."""
from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # settings.py imports this module, so avoid a runtime cycle
    from .settings import Settings


class Tier(StrEnum):
    EMPLOYEE = "employee"
    TEAM_LEAD = "team_lead"
    MANAGER = "manager"
    BOARD = "board"

    @property
    def label(self) -> str:
        return {"employee": "Employee / Advisor", "team_lead": "Team or Department Lead",
                "manager": "Division Head", "board": "Board Member"}[self.value]


class CostCategory(StrEnum):
    VENUE_CONTENT = "venue_content"
    HOSPITALITY = "hospitality"
    SIDE_PROGRAM = "side_program"

    @property
    def label(self) -> str:
        return {"venue_content": "Venue and content", "hospitality": "Hospitality",
                "side_program": "Side program"}[self.value]


class EventPurpose(StrEnum):
    TRAINING = "training"
    PRODUCT_INFORMATION = "product_information"
    MIXED = "mixed"
    LEISURE = "leisure"

    @property
    def label(self) -> str:
        return {"training": "Training", "product_information": "Product information",
                "mixed": "Mixed (professional part + side program)", "leisure": "Leisure"}[self.value]


class OrgType(StrEnum):
    HOST_COMPANY = "host_company"
    BANK = "bank"
    PARTNER = "partner"


class EventFormat(StrEnum):
    REGIONAL = "regional"
    NATIONAL = "national"


class EventStatus(StrEnum):
    PLANNED = "planned"
    HELD = "held"
    SETTLED = "settled"


class InvitationStatus(StrEnum):
    INVITED = "invited"
    REGISTERED = "registered"
    DECLINED = "declined"
    ATTENDED = "attended"
    NO_SHOW = "no_show"


class InvitationSource(StrEnum):
    IMPORT = "import"
    SUGGESTION = "suggestion"
    MANUAL = "manual"


class Light(StrEnum):
    GREEN = "green"
    YELLOW = "yellow"
    ORANGE = "orange"
    RED = "red"

    @property
    def rank(self) -> int:
        return ("green", "yellow", "orange", "red").index(self.value)


class EntryKind(StrEnum):
    SHARE = "share"
    GIFT = "gift"
    INDIVIDUAL = "individual"


class Basis(StrEnum):
    RESERVED = "reserved"
    PROVISIONAL = "provisional"
    SETTLED = "settled"


class Role(StrEnum):
    ORGANISER = "organiser"
    TEAM_LEAD = "team_lead"
    COMPLIANCE = "compliance"

    @property
    def label(self) -> str:
        return {"organiser": "Organiser", "team_lead": "Team Lead", "compliance": "Compliance"}[self.value]


class Decision(StrEnum):
    APPROVED = "approved"
    REJECTED = "rejected"


@dataclass(frozen=True)
class Organisation:
    id: str
    name: str
    type: OrgType
    city: str
    federal_state: str
    macro_region: str


@dataclass(frozen=True)
class Guest:
    id: str
    name: str
    email: str
    organisation_id: str
    tier: Tier
    macro_region: str
    interests: tuple[str, ...] = ()
    limit_override: float | None = None
    is_securities_advisor: bool = False
    holds_public_office: bool = False


@dataclass(frozen=True)
class TierPolicy:
    tier: Tier
    annual_limit_eur: float
    tolerance_pct: float


@dataclass(frozen=True)
class Event:
    id: str
    title: str
    date: datetime.date
    city: str
    macro_region: str
    host_organisation_id: str
    topic: str
    format: EventFormat
    planned_invites: int
    fixed_costs_eur: float
    per_head_variable_eur: float
    gift_value_eur: float
    status: EventStatus = EventStatus.PLANNED
    expected_attendance_rate: float | None = None
    actual_fixed_costs_eur: float | None = None
    actual_per_head_variable_eur: float | None = None
    # Stamped when the invoice is imported (decision D17): a settled event keeps the split it was
    # settled with, so later changes to the settings do not move final numbers. None = not stamped
    # (databases from before D17), in which case the current settings apply.
    settled_allocation_method: str | None = None
    settled_count_individual_costs: bool | None = None
    purpose: EventPurpose = EventPurpose.TRAINING
    created_by: str = ""
    # Parts of fixed_costs_eur and per_head_variable_eur that belong to each category; venue/content
    # and per-head hospitality are the remainders.
    fixed_hospitality_eur: float = 0.0
    fixed_side_program_eur: float = 0.0
    per_head_side_program_eur: float = 0.0
    actual_fixed_hospitality_eur: float | None = None
    actual_fixed_side_program_eur: float | None = None
    actual_per_head_side_program_eur: float | None = None


@dataclass(frozen=True)
class Invitation:
    id: str
    event_id: str
    guest_id: str
    status: InvitationStatus
    receives_gift: bool = True
    planned_individual_eur: float = 0.0
    actual_individual_eur: float | None = None
    source: InvitationSource = InvitationSource.MANUAL
    strategic: bool = False
    strategic_reason: str = ""
    light_at_invite: Light | None = None
    created_at: datetime.datetime | None = None
    # History flag: True once the guest has been REGISTERED (or NO_SHOW, which implies a
    # registration). Only registered guests can be no-shows; it survives later status changes
    # (e.g. a registered guest who then declines).
    was_registered: bool = False
    # Set when this guest was invited instead of a flagged guest on the imported list, so that
    # guest is never replaced twice (review 2026-12-01).
    replaces_guest_id: str | None = None
    # The status before the first check-in import, so a corrected check-in list can restore it
    # (a declined guest listed by mistake goes back to DECLINED) and "declined but attended" is
    # known after a reload (review minor 14). None: not checked in yet, or data from before.
    status_before_checkin: InvitationStatus | None = None
    # The organiser's confirmation that the guest meets the policy for this invitation (None: not asked).
    policy_confirmed: bool | None = None

    def __post_init__(self) -> None:
        if (self.status in (InvitationStatus.REGISTERED, InvitationStatus.NO_SHOW)
                and not self.was_registered):
            object.__setattr__(self, "was_registered", True)


@dataclass(frozen=True)
class LedgerEntry:
    guest_id: str
    event_id: str
    year: int
    kind: EntryKind
    amount_eur: float
    basis: Basis


@dataclass(frozen=True)
class ApprovalRequest:
    id: str
    invitation_id: str
    light: Light
    reason: str
    requested_by: str
    required_roles: tuple[Role, ...]
    created_at: datetime.datetime
    # What the request is about, stored so the audit trail does not depend on the invitation id
    # convention. None only for records made before these were stored (append-only: never filled in).
    event_id: str | None = None
    guest_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "required_roles", tuple(Role(r) for r in self.required_roles))


@dataclass(frozen=True)
class ApprovalDecision:
    request_id: str
    approver: str
    approver_role: Role
    decision: Decision
    decided_at: datetime.datetime


@dataclass(frozen=True)
class EventReview:
    id: str
    event_id: str
    reviewer: str
    reviewer_role: Role
    decision: Decision
    reason: str
    decided_at: datetime.datetime


def _find(items, id: str):
    for item in items:
        if item.id == id:
            return item
    raise KeyError(id)


@dataclass
class Dataset:
    organisations: list[Organisation]
    guests: list[Guest]
    events: list[Event]
    invitations: list[Invitation]
    requests: list[ApprovalRequest]
    decisions: list[ApprovalDecision]
    settings: "Settings"
    event_reviews: list[EventReview] = field(default_factory=list)

    def guest(self, id: str) -> Guest:
        return _find(self.guests, id)

    def event(self, id: str) -> Event:
        return _find(self.events, id)

    def org(self, id: str) -> Organisation:
        return _find(self.organisations, id)

    def invitations_for_event(self, event_id: str) -> list[Invitation]:
        return [i for i in self.invitations if i.event_id == event_id]
