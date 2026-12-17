"""Four-eyes approvals (R6, R6'). Append-only: there is deliberately no delete or update here."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from .models import ApprovalDecision, ApprovalRequest, Decision, Light, Role


class ApprovalError(ValueError):
    """An approval request or decision is not allowed."""


class FourEyesViolation(ApprovalError):
    """The requester tried to decide their own request."""


def _same_person(a: str, b: str) -> bool:
    return a.strip().casefold() == b.strip().casefold()


MIN_RED_JUSTIFICATION = 20  # characters of written business justification a red request needs


def required_roles_for(light: Light) -> tuple[Role, ...]:
    """Orange and red cases need two approvals: a Team Lead and Compliance (R6')."""
    if light in (Light.ORANGE, Light.RED):
        return (Role.TEAM_LEAD, Role.COMPLIANCE)
    raise ApprovalError("Only orange and red cases need an approval.")


def request_approval(invitation_id: str, light: Light, reason: str, requested_by: str,
                     now: datetime, *, event_id: str | None = None, guest_id: str | None = None) -> ApprovalRequest:
    roles = required_roles_for(light)
    if light == Light.RED and len(reason.strip()) < MIN_RED_JUSTIFICATION:
        raise ApprovalError(f"Red cases need a written business justification of at least "
                            f"{MIN_RED_JUSTIFICATION} characters.")
    if not reason.strip():
        raise ApprovalError("A reason is required.")
    if not requested_by.strip():
        raise ApprovalError("Your name is required to request an approval (R6 records who asked).")
    return ApprovalRequest(f"req-{invitation_id}-{uuid.uuid4().hex[:8]}", invitation_id, light,
                           reason.strip(), requested_by, roles, now, event_id, guest_id)


def _decisions_on(req: ApprovalRequest, decisions: list[ApprovalDecision]) -> list[ApprovalDecision]:
    return [d for d in decisions if d.request_id == req.id]


def decide(req: ApprovalRequest, existing: list[ApprovalDecision], approver: str,
           approver_role: Role, decision: Decision, now: datetime) -> ApprovalDecision:
    if not approver.strip():
        raise ApprovalError("Your name is required to decide (R6 records who decided).")
    if _same_person(approver, req.requested_by):
        raise FourEyesViolation("The requester cannot decide their own request (four-eyes principle).")
    if approver_role not in req.required_roles:
        needed = " and ".join(r.label for r in req.required_roles)
        raise ApprovalError(f"This request needs {needed}, not {approver_role.label}.")
    given = _decisions_on(req, existing)
    if any(d.decision == Decision.REJECTED for d in given):
        raise ApprovalError("This request was rejected.")
    if any(d.approver_role == approver_role for d in given):
        raise ApprovalError(f"{approver_role.label} has already decided this request.")
    if any(_same_person(d.approver, approver) for d in given):
        raise FourEyesViolation("The same person cannot give both approvals.")
    return ApprovalDecision(req.id, approver, approver_role, decision, now)


def status_of(req: ApprovalRequest, decisions: list[ApprovalDecision]) -> Literal["pending", "approved", "rejected"]:
    given = _decisions_on(req, decisions)
    if any(d.decision == Decision.REJECTED for d in given):
        return "rejected"
    approved = {d.approver_role for d in given}
    return "approved" if all(r in approved for r in req.required_roles) else "pending"


def missing_roles(req: ApprovalRequest, decisions: list[ApprovalDecision]) -> tuple[Role, ...]:
    """Required roles that have not decided yet."""
    decided = {d.approver_role for d in _decisions_on(req, decisions)}
    return tuple(r for r in req.required_roles if r not in decided)


def is_invitation_cleared(invitation_id: str, light: Light, requests: list[ApprovalRequest],
                          decisions: list[ApprovalDecision]) -> bool:
    """GREEN/YELLOW need nothing; ORANGE/RED need an approved request covering at least this light."""
    return is_cleared(light, [r for r in requests if r.invitation_id == invitation_id], decisions)


def is_cleared(light: Light, own_requests: list[ApprovalRequest], decisions: list[ApprovalDecision]) -> bool:
    """Like is_invitation_cleared, for requests already known to be about this invitation."""
    if light in (Light.GREEN, Light.YELLOW):
        return True
    return any(r.light.rank >= light.rank and status_of(r, decisions) == "approved" for r in own_requests)
