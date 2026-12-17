"""Use cases behind the Streamlit pages: checking an imported guest list, replacements, deciding
which invitations to create, simulated registrations, the post-event check, guest selection and the
guest profile. Pure functions over the dataset; the pages only render the results and persist what
these functions return.
"""
from __future__ import annotations

import dataclasses
import datetime
from collections import Counter
from dataclasses import dataclass

from .approvals import is_cleared, missing_roles, required_roles_for, status_of
from .categories import Parts, actual_parts, category_breakdown, planned_parts
from .costs import planned_cost
from .excel_io import CheckedRow, GuestListImport, InvoiceData, MatchedRow
from .fairness import Candidate, invitation_counts_12m, eligible_pool, rank_candidates, suggest
from .ledger import build_ledger, event_entries, gift_total, pending_reference, used_budget
from .lights import EPSILON, Action, LightResult, light_for_invitation, light_for_total, required_action
from .models import (ApprovalDecision, ApprovalRequest, Basis, CostCategory, Dataset, Decision, Event, EventStatus, Guest,
                     EntryKind, Invitation, InvitationSource, InvitationStatus as St, LedgerEntry, Light, Role, Tier)
from .postevent import Breach, retroactive_breaches
from .review import invitations_allowed, review_status, reviewable_events
from .settings import BankLimit, Settings, bank_limit_for, limit_for

ACTION_LABELS = {
    Action.ALLOW: "Invite",
    Action.WARN: "Invite (close to the limit)",
    Action.NEEDS_APPROVAL: "Needs Team Lead + Compliance approval",
    Action.NEEDS_JUSTIFIED_APPROVAL: "Needs Team Lead + Compliance approval (written justification)",
    Action.BLOCKED: "Blocked (hard block)",
}
SHARE_CAPTION = "All totals are Muster Invest's share only: the prototype cannot see benefits from other providers."
BANK_LIMIT_NOTE = " · Over your bank's acceptance limit (Muster Invest share only)"
ROLE_LABELS = {r: r.label for r in Role}


def role_names(roles: tuple[Role, ...], joiner: str = " and ") -> str:
    """"Team Lead and Compliance": the labels of the roles, in the given order."""
    return joiner.join(r.label for r in roles)
STATUS_LABELS = {St.INVITED: "Invited", St.REGISTERED: "Registered", St.DECLINED: "Declined",
                 St.ATTENDED: "Attended", St.NO_SHOW: "No-show"}


def invitation_id(event_id: str, guest_id: str) -> str:
    """The id an invitation of this guest to this event has (or will have): one per event and guest,
    so an approval can be requested before the invitation is created."""
    return f"inv-{event_id}-{guest_id}"


def find_invitation_target(ds: Dataset, inv_id: str) -> tuple[Event, Guest] | None:
    """Event and guest an invitation id refers to, whether or not the invitation exists yet."""
    for i in ds.invitations:
        if i.id == inv_id:
            return ds.event(i.event_id), ds.guest(i.guest_id)
    guests = {g.id: g for g in ds.guests}
    for e in ds.events:
        prefix = invitation_id(e.id, "")
        if inv_id.startswith(prefix) and inv_id[len(prefix):] in guests:
            return e, guests[inv_id[len(prefix):]]
    return None


def _eur(amount: float) -> str:
    return f"€{amount:,.2f}"


@dataclass(frozen=True)
class GiftWarning:
    """The year's gifts to one person pass the tax threshold (R9): the deduction is lost for all of them."""
    total_eur: float
    threshold_eur: float

    @property
    def text(self) -> str:
        return (f"Gift > {_eur(self.threshold_eur)}/year: tax deduction lost for all gifts to this person "
                f"(gifts this year: {_eur(self.total_eur)})")


@dataclass(frozen=True)
class BankWarning:
    """The guest's total would pass the limit the guest's own bank set (R13). The light is not affected."""
    organisation_name: str
    limit_eur: float
    total_eur: float

    @property
    def text(self) -> str:
        return (f"Over the acceptance limit of {self.organisation_name}: {_eur(self.total_eur)} of "
                f"{_eur(self.limit_eur)} (Muster Invest share only)")


@dataclass(frozen=True)
class CheckedGuest:
    row: MatchedRow
    result: LightResult
    invitations_12m: int
    invitation_id: str
    already_invited: bool
    request_status: str | None  # latest approval request for this invitation: pending/approved/rejected
    cleared: bool               # may be invited now (GREEN/YELLOW, or an approval covers the light)
    request: ApprovalRequest | None = None     # the latest request, if any
    decisions: tuple[ApprovalDecision, ...] = ()  # the decisions given on that request so far
    replaced_by: Guest | None = None           # invited instead of this guest (stored link)
    receives_gift: bool = True                 # the list says yes and the planner did not remove the gift
    gift_warning: GiftWarning | None = None
    bank_warning: BankWarning | None = None

    @property
    def guest(self) -> Guest:
        return self.row.guest


def _requests_for(ds: Dataset, event_id: str, guest_id: str) -> list[ApprovalRequest]:
    """Requests about this guest at this event: by the stored event and guest, or for older records
    by the invitation id convention."""
    inv_id = invitation_id(event_id, guest_id)
    return [r for r in ds.requests if (r.event_id, r.guest_id) == (event_id, guest_id)
            or (r.event_id is None and r.invitation_id == inv_id)]


def _cleared(ds: Dataset, event_id: str, guest_id: str, light: Light) -> bool:
    return is_cleared(light, _requests_for(ds, event_id, guest_id), ds.decisions)


def request_target(ds: Dataset, r: ApprovalRequest) -> tuple[Event, Guest] | None:
    """Event and guest a request is about: the stored ids, or for older records the invitation id."""
    if r.event_id is not None and r.guest_id is not None:
        events = {e.id: e for e in ds.events}
        guests = {g.id: g for g in ds.guests}
        if r.event_id in events and r.guest_id in guests:
            return events[r.event_id], guests[r.guest_id]
        return None
    return find_invitation_target(ds, r.invitation_id)


def decisions_on(req: ApprovalRequest | None, decisions: list[ApprovalDecision]) -> tuple[ApprovalDecision, ...]:
    """The decisions given on a request, in the order they were made."""
    if req is None:
        return ()
    return tuple(sorted((d for d in decisions if d.request_id == req.id), key=lambda d: d.decided_at))


def decided_by_text(decisions: tuple[ApprovalDecision, ...] | list[ApprovalDecision]) -> str:
    """"Team Lead (Tom Teamlead); Compliance (Cora Compliance)": who decided, for the tables."""
    return "; ".join(f"{d.approver_role.label} ({d.approver})" for d in decisions)


def check_guest_list(ds: Dataset, event: Event, imported: GuestListImport, as_of: datetime.date,
                     no_gift: frozenset[str] = frozenset()) -> list[CheckedGuest]:
    """Light, required action, warnings and approval status for every matched row of an imported list.

    The guests in `no_gift` get no gift at this event. The gift and bank-limit warnings use the
    event's year and never change the light."""
    ledger = build_ledger(ds.events, ds.invitations, ds.settings)
    counts = invitation_counts_12m(as_of, ds.events, ds.invitations)
    stored = {i.guest_id: i for i in ds.invitations if i.event_id == event.id}
    invited = set(stored)
    replaced_by = _replaced_by(ds, event)
    year = event.date.year
    result = []
    for row in imported.matched:
        guest = row.guest
        inv_id = invitation_id(event.id, guest.id)
        if guest.id in stored:  # an invitation keeps its own gift and travel cost; the list and the tick are moot
            hypothetical = stored[guest.id]
            receives_gift = hypothetical.receives_gift
        else:
            receives_gift = row.receives_gift and guest.id not in no_gift
            hypothetical = Invitation(inv_id, event.id, guest.id, St.INVITED, receives_gift=receives_gift,
                                      planned_individual_eur=row.travel_cost_eur)
        light = light_for_invitation(guest, event, hypothetical, ledger, ds.settings)
        gift_warning = bank_warning = None
        # Earlier gifts count even when this event has none: the deduction of the year may already be lost.
        gifts = (gift_total(guest.id, year, ledger, exclude_event_id=event.id)
                 + (event.gift_value_eur if receives_gift else 0.0))
        if gifts > ds.settings.gift_tax_threshold_eur + EPSILON:
            gift_warning = GiftWarning(gifts, ds.settings.gift_tax_threshold_eur)
        bank_limit = bank_limit_for(guest, ds.settings)
        total = light.used_eur + light.this_event_eur
        if bank_limit is not None and total > bank_limit.annual_limit_eur + EPSILON:
            bank_warning = BankWarning(ds.org(guest.organisation_id).name, bank_limit.annual_limit_eur, total)
        own = _requests_for(ds, event.id, guest.id)
        latest = max(own, key=lambda r: r.created_at) if own else None
        result.append(CheckedGuest(
            row, light, counts.get(guest.id, 0), inv_id, guest.id in invited,
            status_of(latest, ds.decisions) if latest else None,
            is_cleared(light.light, own, ds.decisions),
            latest, decisions_on(latest, ds.decisions), replaced_by.get(guest.id),
            receives_gift, gift_warning, bank_warning))
    return result


def _replaced_by(ds: Dataset, event: Event) -> dict[str, Guest]:
    """Listed guest id -> the guest invited to the event in their place."""
    return {i.replaces_guest_id: ds.guest(i.guest_id) for i in ds.invitations
            if i.event_id == event.id and i.replaces_guest_id}


def _in_role_order(req: ApprovalRequest, decisions: tuple[ApprovalDecision, ...]) -> list[ApprovalDecision]:
    """One decision per required role, in the order of the roles (not of the decision times)."""
    return [d for role in req.required_roles for d in decisions if d.approver_role == role][:len(req.required_roles)]


def approval_text(c: CheckedGuest) -> str | None:
    """Where the guest's latest approval request stands, for the guest card on the page."""
    r = c.request
    if r is None:
        return None
    if c.request_status == "rejected":
        d = next(d for d in c.decisions if d.decision == Decision.REJECTED)
        return f"Rejected by {d.approver_role.label} ({d.approver})"
    if c.request_status == "pending":
        approvals = sum(1 for d in c.decisions if d.decision == Decision.APPROVED)
        waiting = role_names(missing_roles(r, list(c.decisions)))
        return (f"Approval requested by {r.requested_by} · {approvals} of {len(r.required_roles)} approvals · "
                f"waiting for {waiting}")
    if not c.cleared:  # approved for a lower light; the guest's light has risen since (review 2026-12-01)
        return (f"Approved as {r.light.value}, but the guest is now {c.result.light.value}: "
                f"a new request with a written justification is needed")
    return "Approved by " + " and ".join(f"{d.approver_role.label} ({d.approver})"
                                         for d in _in_role_order(r, c.decisions))


def outgrown_approval(c: CheckedGuest) -> bool:
    """An approved request that no longer covers the guest's light: a new request is needed."""
    return c.request_status == "approved" and not c.cleared


def light_counts(checked: list[CheckedGuest]) -> dict[Light, int]:
    counts = Counter(c.result.light for c in checked)
    return {light: counts[light] for light in Light}


def replacements(ds: Dataset, event: Event, checked: list[CheckedGuest], as_of: datetime.date) -> dict[str, Candidate]:
    """A fair same-tier replacement (R5 ranking) for every ORANGE/RED row, keyed by guest id.

    Replacements are distinct and exclude guests on the list or already invited to the event.
    Rows that were already replaced get none.
    """
    flagged = [c for c in checked if c.result.light in (Light.ORANGE, Light.RED) and c.replaced_by is None]
    if not flagged:
        return {}
    excluded = {c.guest.id for c in checked} | {i.guest_id for i in ds.invitations if i.event_id == event.id}
    pool = eligible_pool(event, ds.guests, excluded)
    ledger = build_ledger(ds.events, ds.invitations, ds.settings)
    ranked_by_tier: dict = {}
    taken: set[str] = set()
    result: dict[str, Candidate] = {}
    for c in flagged:
        tier = c.guest.tier
        if tier not in ranked_by_tier:
            ranked_by_tier[tier] = rank_candidates(event, [g for g in pool if g.tier == tier], ds.events,
                                                   ds.invitations, ledger, ds.settings, as_of)
        # only guests who can be invited without an approval: an orange or red replacement would be stuck,
        # because the request button belongs to the listed guest (review 2026-12-01)
        pick = next((cand for cand in ranked_by_tier[tier] if cand.guest.id not in taken
                     and cand.light in (Light.GREEN, Light.YELLOW)), None)
        if pick is not None:
            taken.add(pick.guest.id)
            result[c.guest.id] = pick
    return result


@dataclass(frozen=True)
class InvitePlan:
    created: list[Invitation]
    already_invited: list[Guest]
    waiting_for_approval: list[Guest]
    blocked: list[Guest]
    already_replaced: list[Guest] = dataclasses.field(default_factory=list)
    review_status: str = "not_needed"  # Compliance event review: nothing is created while it is pending or rejected


def plan_invitations(ds: Dataset, event: Event, checked: list[CheckedGuest], use_replacement: dict[str, Candidate],
                     now: datetime.datetime) -> InvitePlan:
    """Invitations to create for a checked list (R3): GREEN/YELLOW always; ORANGE/RED only with an
    approved request; never when the hard block applies. Rows in `use_replacement` invite the
    replacement instead and record whom it replaces. Guests already invited to the event, and rows
    already replaced, are skipped. While the event waits for its Compliance review (R11), nothing is created."""
    status = review_status(event, ds.event_reviews, ds.settings)
    if not invitations_allowed(status):
        return InvitePlan([], [], [], [], [], status)
    invited = {i.guest_id for i in ds.invitations if i.event_id == event.id}
    created: list[Invitation] = []
    already: list[Guest] = []
    waiting: list[Guest] = []
    blocked: list[Guest] = []
    replaced: list[Guest] = []
    for c in checked:
        if c.replaced_by is not None:
            replaced.append(c.guest)
            continue
        if c.guest.id in use_replacement:
            cand = use_replacement[c.guest.id]
            guest, light, gift, travel, source = cand.guest, cand.light, True, 0.0, InvitationSource.SUGGESTION
            replaces = c.guest.id
        else:
            guest, light, source = c.guest, c.result.light, InvitationSource.IMPORT
            gift, travel, replaces = c.receives_gift, c.row.travel_cost_eur, None
        inv_id = invitation_id(event.id, guest.id)
        if guest.id in invited or any(i.guest_id == guest.id for i in created):
            already.append(guest)
        elif required_action(light, ds.settings) == Action.BLOCKED:
            blocked.append(guest)
        elif not _cleared(ds, event.id, guest.id, light):
            waiting.append(guest)
        else:
            created.append(Invitation(inv_id, event.id, guest.id, St.INVITED, receives_gift=gift,
                                      planned_individual_eur=travel, source=source, light_at_invite=light,
                                      created_at=now, replaces_guest_id=replaces))
    return InvitePlan(created, already, waiting, blocked, replaced, status)


def simulate_registrations(invs: list[Invitation]) -> list[Invitation]:
    """Demo stand-in for the registration tool: every INVITED invitation becomes REGISTERED and, as
    the registration tool would record it, the guest confirms the bank's gift policy (R17): except every
    tenth one (by guest id), who stays unconfirmed. Returns only the changed invitations."""
    invited = sorted((i for i in invs if i.status == St.INVITED), key=lambda i: i.guest_id)
    return [dataclasses.replace(i, status=St.REGISTERED, policy_confirmed=None if n % 10 == 9 else True)
            for n, i in enumerate(invited)]


def moot_reason(ds: Dataset, r: ApprovalRequest) -> str | None:
    """Why an undecided request no longer needs a decision, or None if it still does. The request
    itself stays untouched (append-only); it only leaves the queue."""
    target = request_target(ds, r)
    if target is None:
        return None
    event, guest = target
    if event.status != EventStatus.PLANNED:
        return "the event is no longer planned"
    if any(i.event_id == event.id and i.replaces_guest_id == guest.id for i in ds.invitations):
        return "the guest was replaced"
    return None


def open_requests(ds: Dataset) -> list[ApprovalRequest]:
    """Requests still waiting for at least one decision, and still needed."""
    return [r for r in ds.requests if status_of(r, ds.decisions) == "pending" and moot_reason(ds, r) is None]


def pending_requests(ds: Dataset, role: Role) -> list[ApprovalRequest]:
    """Open requests that still wait for a decision by `role` (review minor 15)."""
    return [r for r in open_requests(ds) if role in missing_roles(r, ds.decisions)]


def moot_requests(ds: Dataset) -> list[tuple[ApprovalRequest, str]]:
    """Undecided requests that no longer need a decision, with the reason."""
    result = []
    for r in ds.requests:
        if status_of(r, ds.decisions) == "pending":
            why = moot_reason(ds, r)
            if why is not None:
                result.append((r, why))
    return result


def _note(c: CheckedGuest, inv: Invitation | None, replacement: Candidate | None) -> str:
    """What happened to a listed guest, in words the host bank understands."""
    approved = c.request_status == "approved"
    approvers = role_names(tuple(d.approver_role for d in _in_role_order(c.request, c.decisions))) if c.request else ""
    needs = role_names(required_roles_for(Light.ORANGE), " + ")  # "Team Lead + Compliance"
    if inv is not None:
        status = STATUS_LABELS[inv.status]
        return f"{status} · exception approved by {approvers}" if approved else status
    if c.replaced_by is not None:
        return f"Not invited: replaced by {c.replaced_by.name}"
    if replacement is not None:
        return f"Not invited: replaced by {replacement.guest.name}"
    if c.result.action == Action.BLOCKED:
        return "Not invited: blocked (hard block)"
    if c.request is not None:
        if c.request_status == "pending":
            return f"Waiting for {role_names(missing_roles(c.request, list(c.decisions)))} approval"
        if approved and c.cleared:
            return f"Exception approved by {approvers} · not invited yet"
        if approved:
            return f"Not invited: now {c.result.light.value}, needs {needs} approval"
        rejected = next(d for d in c.decisions if d.decision == Decision.REJECTED)
        return f"Not invited: exception rejected by {rejected.approver_role.label}"
    if c.result.action == Action.ALLOW:
        return "Can be invited"
    if c.result.action == Action.WARN:
        return "Can be invited (close to the limit)"
    return f"Not invited: needs {needs} approval"


def _row(ds: Dataset, g: Guest, result: LightResult, note: str) -> CheckedRow:
    return CheckedRow(g.name, g.email, ds.org(g.organisation_id).name, g.tier.label, result.this_event_eur,
                      result.light, note)


def checked_rows(ds: Dataset, event: Event, checked: list[CheckedGuest],
                 use_replacement: dict[str, Candidate]) -> list[CheckedRow]:
    """Rows for the coloured Excel sent back to the host bank: one per listed guest, then one per
    replacement. The Note says what happened to each row; budget used and limit stay internal.

    `use_replacement` is the page's current choice (listed guest id -> replacement) for rows not
    replaced yet. Replacements already invited carry the link to the guest they replace; older ones
    without it (source SUGGESTION) are listed as "Added as replacement"."""
    invs = {i.guest_id: i for i in ds.invitations if i.event_id == event.id}
    rows = [_row(ds, c.guest, c.result, _note(c, invs.get(c.guest.id), use_replacement.get(c.guest.id))
                 + (BANK_LIMIT_NOTE if c.bank_warning else ""))  # no amounts: the bank sees only the fact (D12)
            for c in checked]
    extras: list[tuple[Guest, str | None]] = [  # (replacement, name of the guest it replaces)
        (c.replaced_by, c.guest.name) if c.replaced_by is not None else (use_replacement[c.guest.id].guest, c.guest.name)
        for c in checked if c.replaced_by is not None or c.guest.id in use_replacement]
    seen = {c.guest.id for c in checked} | {g.id for g, _ in extras}
    extras += [(ds.guest(i.guest_id), ds.guest(i.replaces_guest_id).name if i.replaces_guest_id else None)
               for i in ds.invitations
               if i.event_id == event.id and i.source == InvitationSource.SUGGESTION and i.guest_id not in seen]
    ledger = build_ledger(ds.events, ds.invitations, ds.settings) if extras else []
    for g, replaces in extras:
        inv = invs.get(g.id)
        # a replacement not invited yet is priced like plan_invitations creates it: gift, no travel
        hypothetical = inv or Invitation(invitation_id(event.id, g.id), event.id, g.id, St.INVITED)
        result = light_for_invitation(g, event, hypothetical, ledger, ds.settings)
        status = STATUS_LABELS[inv.status] if inv else "not invited yet"
        rows.append(_row(ds, g, result, f"Replacement for {replaces} · {status}" if replaces
                         else f"Added as replacement · {status}"))
    return rows


# --- post-event check (R4) ---------------------------------------------------------------------
def declined_but_attended(invs: list[Invitation]) -> set[str]:
    """Guests who had declined but were on the check-in list (charged, listed for review, R4)."""
    return {i.guest_id for i in invs if i.status == St.ATTENDED and i.status_before_checkin == St.DECLINED}


def _before_checkin(i: Invitation, declined: set[str]) -> Invitation:
    """The invitation as it stood before the check-in: the stored earlier status where it is known;
    otherwise declined guests were DECLINED, and the rest REGISTERED if they had registered, else INVITED."""
    if i.status_before_checkin is not None:
        return dataclasses.replace(i, status=i.status_before_checkin)
    if i.guest_id in declined:
        return dataclasses.replace(i, status=St.DECLINED)
    return dataclasses.replace(i, status=St.REGISTERED if i.was_registered else St.INVITED)


def ledger_before_checkin(ds: Dataset, event: Event, declined: set[str] = frozenset()) -> list[LedgerEntry]:
    """The ledger as it stood before the event: registered guests hold their reservation; guests
    who had declined and walk-ins hold nothing. Uses each invitation's status from before the
    check-in where it is known; otherwise `declined` and `was_registered`."""
    events = [dataclasses.replace(e, status=EventStatus.PLANNED) if e.id == event.id else e for e in ds.events]
    return build_ledger(events, [_before_checkin(i, declined) if i.event_id == event.id else i
                                 for i in ds.invitations], ds.settings)


@dataclass(frozen=True)
class BreachRow:
    guest: Guest
    breach: Breach
    cause: str  # "declined but attended", "low attendance" or "attended without registration"


def ledger_by_guest(ds: Dataset) -> dict[str, list[LedgerEntry]]:
    """The ledger as it stands, grouped by guest. Build it once to check many events."""
    by_guest: dict[str, list[LedgerEntry]] = {}
    for x in build_ledger(ds.events, ds.invitations, ds.settings):
        by_guest.setdefault(x.guest_id, []).append(x)
    return by_guest


def post_event_breaches(ds: Dataset, event: Event, declined: set[str] = frozenset(),
                        by_guest: dict[str, list[LedgerEntry]] | None = None) -> list[BreachRow]:
    """Guests whose yearly light became ORANGE/RED because of this event, compared with the
    ledger before the event, with the cause. "Declined but attended" comes from the stored
    status before the check-in, plus `declined` for data from before that was stored.

    Only the guests charged for the event matter, so only their entries are compared; pass
    `by_guest` (from `ledger_by_guest`) to check many events without rebuilding the ledger."""
    invs = [i for i in ds.invitations if i.event_id == event.id]
    declined = set(declined) | declined_but_attended(invs)
    if by_guest is None:
        by_guest = ledger_by_guest(ds)
    planned = dataclasses.replace(event, status=EventStatus.PLANNED)
    charged = {x.guest_id for x in event_entries(event, invs, ds.settings)}
    reserved = event_entries(planned, [_before_checkin(i, declined) for i in invs], ds.settings)
    after = [x for g in charged for x in by_guest.get(g, [])]
    before = [x for x in after if x.event_id != event.id] + [x for x in reserved if x.guest_id in charged]
    by_inv = {i.guest_id: i for i in invs}
    rows = []
    for b in retroactive_breaches(event.id, event.date.year, [g for g in ds.guests if g.id in charged], before,
                                  after, ds.settings):
        inv = by_inv.get(b.guest_id)
        if b.guest_id in declined:
            cause = "declined but attended"
        elif inv is not None and inv.was_registered:
            cause = "low attendance"
        else:
            cause = "attended without registration"
        rows.append(BreachRow(ds.guest(b.guest_id), b, cause))
    return rows


def invoice_by_guest(invoice: InvoiceData, guests: list[Guest]) -> tuple[dict[str, float] | None, list[str]]:
    """Individual costs of an invoice keyed by guest id, and the emails that match no guest.
    None when the invoice has no individual-cost data (existing travel and hotel stay)."""
    if invoice.individual_by_email is None:
        return None, []
    by_email = {g.email.strip().casefold(): g.id for g in guests}
    matched: dict[str, float] = {}
    unknown: list[str] = []
    for email, amount in invoice.individual_by_email.items():
        gid = by_email.get(email.strip().casefold())
        if gid is None:
            unknown.append(email)
        else:
            matched[gid] = matched.get(gid, 0.0) + amount
    return matched, unknown


# --- guest selection (R5, strategic flag) --------------------------------------------------------
@dataclass(frozen=True)
class SelectionRow:
    candidate: Candidate
    rank: int              # 1-based within the tier
    fair: bool             # in the fair top N of its tier
    this_event_eur: float  # planned cost if invited (gift, no travel)
    ratio: float           # (used + this event) / limit
    action: Action


def selection_candidates(ds: Dataset, event: Event, tier_counts: dict[Tier, int], as_of: datetime.date,
                         topic_filter: bool = False, extra: int = 10) -> list[SelectionRow]:
    """Per tier the fair top N (as `suggest` picks them) followed by the next `extra` candidates
    of the same R5 ranking, so a strategic pick can be made from further down."""
    ledger = build_ledger(ds.events, ds.invitations, ds.settings)
    fair_ids = {c.guest.id for c in suggest(event, tier_counts, ds, as_of, topic_filter, ledger)}
    already = {i.guest_id for i in ds.invitations if i.event_id == event.id}
    pool = eligible_pool(event, ds.guests, already, topic_filter)
    this_event = planned_cost(event, Invitation("hyp", event.id, "", St.INVITED, receives_gift=True), ds.settings)
    rows: list[SelectionRow] = []
    for tier in Tier:
        n = tier_counts.get(tier, 0)
        if n <= 0:
            continue
        ranked = rank_candidates(event, [g for g in pool if g.tier == tier], ds.events, ds.invitations, ledger,
                                 ds.settings, as_of)
        for k, c in enumerate(ranked[:n + extra]):
            ratio = (c.used_eur + this_event) / c.limit_eur if c.limit_eur > 0 else float("inf")
            rows.append(SelectionRow(c, k + 1, c.guest.id in fair_ids, this_event, ratio,
                                     required_action(c.light, ds.settings)))
    return rows


@dataclass(frozen=True)
class Pick:
    guest_id: str
    strategic: bool = False
    reason: str = ""


@dataclass(frozen=True)
class SelectionPlan:
    created: list[Invitation]
    needs_reason: list[Guest]    # picked outside the fair top N without "strategic" and a reason
    needs_approval: list[Guest]  # ORANGE/RED without an approval (R3): not invited
    blocked: list[Guest] = dataclasses.field(default_factory=list)  # ORANGE/RED under the hard block
    review_status: str = "not_needed"  # Compliance event review: nothing is created while it is pending or rejected


def plan_selection(ds: Dataset, event: Event, rows: list[SelectionRow], picks: list[Pick],
                   now: datetime.datetime) -> SelectionPlan:
    """Invitations for the picked guests (source SUGGESTION). A pick outside the fair top N is
    strategic and needs a reason (R5); until every such pick has one, nothing is created.
    ORANGE/RED guests are only invited with an approval, as on Check Guest List (R3). While the event
    waits for its Compliance review (R11), nothing is created."""
    status = review_status(event, ds.event_reviews, ds.settings)
    if not invitations_allowed(status):
        return SelectionPlan([], [], [], [], status)
    by_id = {r.candidate.guest.id: r for r in rows}
    created: list[Invitation] = []
    needs_reason: list[Guest] = []
    needs_approval: list[Guest] = []
    blocked: list[Guest] = []
    for p in picks:
        row = by_id[p.guest_id]
        g, light = row.candidate.guest, row.candidate.light
        strategic = not row.fair
        if strategic and not (p.strategic and p.reason.strip()):
            needs_reason.append(g)
            continue
        inv_id = invitation_id(event.id, g.id)
        if row.action == Action.BLOCKED:
            blocked.append(g)
            continue
        if not _cleared(ds, event.id, g.id, light):
            needs_approval.append(g)
            continue
        created.append(Invitation(inv_id, event.id, g.id, St.INVITED, receives_gift=True,
                                  source=InvitationSource.SUGGESTION, strategic=strategic,
                                  strategic_reason=p.reason.strip() if strategic else "",
                                  light_at_invite=light, created_at=now))
    return SelectionPlan([] if needs_reason else created, needs_reason, needs_approval, blocked, status)


# --- guest profile -------------------------------------------------------------------------------
@dataclass(frozen=True)
class BreakdownRow:
    """What one event costs a guest, by category; share, gift and travel add up to the ledger entries."""
    event: Event
    basis: Basis
    by_category: Parts        # all categories, whether or not the settings count them
    gift_eur: float
    individual_eur: float


@dataclass(frozen=True)
class GuestProfile:
    guest: Guest
    year: int
    limit_eur: float
    used_eur: float
    pending_eur: float          # open invitations to planned events, not reserved yet (R1)
    if_all_accepted_eur: float  # used + pending
    light: Light
    entries: list[tuple[LedgerEntry, Event]]
    requests: list[tuple[ApprovalRequest, tuple[ApprovalDecision, ...], Event]]
    gift_total_eur: float
    bank_limit: BankLimit | None
    breakdown: list[BreakdownRow]  # one row per event, in the order of `entries`


def _breakdown(ds: Dataset, guest_id: str, entries: list[tuple[LedgerEntry, Event]]) -> list[BreakdownRow]:
    by_event: dict[str, tuple[Event, list[LedgerEntry]]] = {}
    for x, event in entries:
        by_event.setdefault(event.id, (event, []))[1].append(x)
    nothing = {c: 0.0 for c in CostCategory}
    return [BreakdownRow(
        event, mine[0].basis,
        category_breakdown(event, ds.invitations_for_event(event.id), ds.settings).get(guest_id, nothing),
        sum(x.amount_eur for x in mine if x.kind == EntryKind.GIFT),
        sum(x.amount_eur for x in mine if x.kind == EntryKind.INDIVIDUAL))
        for event, mine in by_event.values()]


def guest_profile(ds: Dataset, guest_id: str, year: int) -> GuestProfile:
    g = ds.guest(guest_id)
    ledger = build_ledger(ds.events, ds.invitations, ds.settings)
    events = {e.id: e for e in ds.events}
    used = used_budget(guest_id, year, ledger)
    pending = pending_reference(guest_id, year, ds.events, ds.invitations, ds.settings)
    entries = [(x, events[x.event_id]) for x in ledger if x.guest_id == guest_id and x.year == year]
    entries.sort(key=lambda pair: (pair[1].date, pair[1].title, pair[0].kind.value))
    requests = []
    for r in sorted(ds.requests, key=lambda r: r.created_at):
        target = request_target(ds, r)
        if target is not None and target[1].id == guest_id:
            requests.append((r, decisions_on(r, ds.decisions), target[0]))
    return GuestProfile(g, year, limit_for(g, ds.settings), used, pending, used + pending,
                        light_for_total(g, year, ledger, ds.settings), entries, requests,
                        gift_total(guest_id, year, ledger), bank_limit_for(g, ds.settings),
                        _breakdown(ds, guest_id, entries))


def find_guests(ds: Dataset, query: str, limit: int = 50) -> list[Guest]:
    """Guests whose name or email contains `query`, ignoring case."""
    q = query.strip().casefold()
    if not q:
        return []
    return [g for g in ds.guests if q in g.name.casefold() or q in g.email.casefold()][:limit]


# --- dashboard (screen 1) ------------------------------------------------------------------------
@dataclass(frozen=True)
class DashboardSummary:
    lights: dict[Light, int]   # guests per light for the year's total (reserved included)
    retroactive_breaches: int  # orange/red on held and settled costs, worse than any light accepted at invitation
    pending_approvals: int
    strategic_picks: int       # strategic invitations to events of the year
    event_reviews_pending: int = 0      # planned events waiting for their Compliance review
    gift_threshold_crossings: int = 0   # guests whose gifts of the year are above the tax threshold
    compliance_queue_items: int = 0     # open red requests + pending reviews + breaches + hospitality over the cap


def dashboard_summary(ds: Dataset, year: int) -> DashboardSummary:
    ledger = build_ledger(ds.events, ds.invitations, ds.settings)
    by_guest: dict[str, list[LedgerEntry]] = {}
    for x in ledger:
        if x.year == year:
            by_guest.setdefault(x.guest_id, []).append(x)
    lights = Counter(light_for_total(g, year, by_guest.get(g.id, []), ds.settings) for g in ds.guests)
    year_events = {e.id for e in ds.events if e.date.year == year}
    # the highest light any of the guest's invitations this year was accepted at (an approved
    # exception counts as accepted, review minor 11)
    accepted: dict[str, int] = {}
    for i in ds.invitations:
        if i.event_id in year_events and i.light_at_invite is not None:
            accepted[i.guest_id] = max(accepted.get(i.guest_id, -1), i.light_at_invite.rank)
    breaches = 0
    for g in ds.guests:
        if g.id not in accepted:
            continue
        held = [x for x in by_guest.get(g.id, []) if x.basis != Basis.RESERVED]
        now = light_for_total(g, year, held, ds.settings)
        if now in (Light.ORANGE, Light.RED) and now.rank > accepted[g.id]:
            breaches += 1
    pending = len(open_requests(ds))
    strategic = sum(1 for i in ds.invitations if i.event_id in year_events and i.strategic)
    threshold = ds.settings.gift_tax_threshold_eur + EPSILON
    crossings = sum(1 for g in ds.guests
                    if sum(x.amount_eur for x in by_guest.get(g.id, []) if x.kind == EntryKind.GIFT) > threshold)
    queue = compliance_queue(ds, year)
    items = (len(queue.red_requests) + len(queue.event_reviews) + len(queue.breaches)
             + len(queue.hospitality_over_cap))
    return DashboardSummary({light: lights[light] for light in Light}, breaches, pending, strategic,
                            len(queue.event_reviews), crossings, items)


# --- Compliance queue (R15) ----------------------------------------------------------------------
def actual_hospitality_per_attendee(event: Event, invs: list[Invitation]) -> float | None:
    """Hospitality cost per attendee of a held or settled event: the fixed part divided by the attendees
    plus the hospitality per head (the invoiced amounts once settled). None for a planned event or
    when nobody attended."""
    if event.status == EventStatus.PLANNED:
        return None
    attended = sum(1 for i in invs if i.status == St.ATTENDED)
    if attended == 0:
        return None
    fixed, per_head = actual_parts(event) if event.status == EventStatus.SETTLED else planned_parts(event)
    return fixed[CostCategory.HOSPITALITY] / attended + per_head[CostCategory.HOSPITALITY]


@dataclass(frozen=True)
class HospitalityOverCap:
    event: Event
    per_attendee_eur: float
    cap_eur: float


@dataclass(frozen=True)
class ComplianceQueue:
    red_requests: list[ApprovalRequest]       # open requests about red guests
    event_reviews: list[Event]                # planned events waiting for their Compliance review
    breaches: list[BreachRow]                 # retroactive breaches of the year's held and settled events
    hospitality_over_cap: list[HospitalityOverCap]


def hospitality_over_cap(event: Event, invs: list[Invitation], s: Settings) -> HospitalityOverCap | None:
    """The event's hospitality per attendee against the cap, if it is above it; None otherwise."""
    per_attendee = actual_hospitality_per_attendee(event, invs)
    cap = s.hospitality_cap_per_person_eur
    if per_attendee is not None and per_attendee > cap + EPSILON:
        return HospitalityOverCap(event, per_attendee, cap)
    return None


def compliance_queue(ds: Dataset, year: int) -> ComplianceQueue:
    """What Compliance has to look at: open red requests, pending event reviews, retroactive breaches
    and hospitality above the cap at held and settled events of `year`."""
    red = [r for r in open_requests(ds) if r.light == Light.RED]
    reviews = [e for e, _, status in reviewable_events(ds) if status == "pending"]
    breaches: list[BreachRow] = []
    over: list[HospitalityOverCap] = []
    by_guest = ledger_by_guest(ds)
    for e in sorted(ds.events, key=lambda e: (e.date, e.title)):
        if e.date.year != year or e.status not in (EventStatus.HELD, EventStatus.SETTLED):
            continue
        breaches.extend(post_event_breaches(ds, e, by_guest=by_guest))
        flagged = hospitality_over_cap(e, ds.invitations_for_event(e.id), ds.settings)
        if flagged is not None:
            over.append(flagged)
    return ComplianceQueue(red, reviews, breaches, over)



# --- event and year choices (review 2026-12-01) ---------------------------------------------------
POST_EVENT_WINDOW_DAYS = 365


def post_event_choices(ds: Dataset, today: datetime.date) -> list[Event]:
    """Events the Post-Event page offers: planned and held ones, and events settled within the last
    12 months, so a December event invoiced in January still accepts walk-ins (R4)."""
    start = today - datetime.timedelta(days=POST_EVENT_WINDOW_DAYS)
    return sorted((e for e in ds.events if e.status in (EventStatus.PLANNED, EventStatus.HELD)
                   or (e.status == EventStatus.SETTLED and e.date > start)), key=lambda e: (e.date, e.title))


def data_years(ds: Dataset) -> list[int]:
    """Calendar years that have events, newest first."""
    return sorted({e.date.year for e in ds.events}, reverse=True)


def default_year(ds: Dataset, today: datetime.date) -> int:
    """The latest year with events up to today's year (else the latest year with events)."""
    years = data_years(ds)
    if not years:
        return today.year
    return next((y for y in years if y <= today.year), years[0])
