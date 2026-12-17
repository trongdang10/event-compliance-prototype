"""Compliance event review (R11, R12): leisure events and events with high hospitality per person need
a Compliance review before invitations can be created. Reviews are append-only."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from .approvals import ApprovalError, FourEyesViolation
from .costs import planned_share_by_category
from .lights import EPSILON
from .models import CostCategory, Dataset, Decision, Event, EventPurpose, EventReview, EventStatus, Role
from .settings import Settings

ReviewStatus = Literal["not_needed", "pending", "approved", "rejected"]


def planned_hospitality_per_person(event: Event, s: Settings) -> float:
    """Planned hospitality cost per guest (fixed part shared among the expected guests plus per head)."""
    return planned_share_by_category(event, s)[CostCategory.HOSPITALITY]


def review_triggers(event: Event, s: Settings) -> list[str]:
    """Why the event needs a Compliance review; empty when it needs none."""
    triggers = []
    if event.purpose == EventPurpose.LEISURE:
        triggers.append("Leisure event")
    hospitality = planned_hospitality_per_person(event, s)
    cap = s.hospitality_cap_per_person_eur
    if hospitality > cap + EPSILON:
        triggers.append(f"Hospitality €{hospitality:.2f} per person is above the €{cap:.2f} cap")
    return triggers


def review_status(event: Event, reviews: list[EventReview], s: Settings) -> ReviewStatus:
    """The latest review of the event decides; without one the event waits for Compliance."""
    if not review_triggers(event, s):
        return "not_needed"
    own = [(r.decided_at, k, r) for k, r in enumerate(reviews) if r.event_id == event.id]
    if not own:
        return "pending"
    latest = max(own, key=lambda x: x[:2])[2]
    return "approved" if latest.decision == Decision.APPROVED else "rejected"


def review_event(event: Event, reviewer: str, reviewer_role: Role, decision: Decision, reason: str,
                 now: datetime, s: Settings) -> EventReview:
    if reviewer_role != Role.COMPLIANCE:
        raise ApprovalError("Only Compliance reviews events.")
    if not reviewer.strip():
        raise ApprovalError("Your name is required to review an event.")
    if not reason.strip():
        raise ApprovalError("A reason is required.")
    if event.created_by.strip() and event.created_by.strip().casefold() == reviewer.strip().casefold():
        raise FourEyesViolation("The person who created the event cannot review it.")
    if not review_triggers(event, s):
        raise ApprovalError("This event needs no review.")
    return EventReview(f"rev-{event.id}-{uuid.uuid4().hex[:8]}", event.id, reviewer, reviewer_role, decision,
                       reason.strip(), now)


def reviewable_events(ds: Dataset) -> list[tuple[Event, list[str], ReviewStatus]]:
    """Planned events that need a Compliance review, with their triggers and review status, by date."""
    rows = []
    for e in sorted(ds.events, key=lambda e: (e.date, e.title)):
        if e.status != EventStatus.PLANNED:
            continue
        triggers = review_triggers(e, ds.settings)
        if triggers:
            rows.append((e, triggers, review_status(e, ds.event_reviews, ds.settings)))
    return rows


def invitations_allowed(status: str) -> bool:
    """False while a Compliance review is pending or rejected: no invitations can be created."""
    return status in ("not_needed", "approved")
