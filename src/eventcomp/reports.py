"""Outputs for the host banks and the tax department: the § 37b list (R16.1) and the annual bank report (R16.2).

Everything is derived from events and invitations on every call, like the ledger. The § 37b list
ignores the counted-categories setting: tax law cares about what the guest received, not about
what counts toward the limit.
"""
from __future__ import annotations

from dataclasses import dataclass

from .categories import actual_parts, category_breakdown
from .ledger import allocation_count
from .models import (Basis, CostCategory, Dataset, Event, EventStatus, Guest, Invitation, InvitationStatus as St,
                     Organisation)


@dataclass(frozen=True)
class Section37bRow:
    guest: Guest
    event: Event
    side_program_eur: float
    individual_eur: float
    gift_eur: float
    base_eur: float
    tax_estimate_eur: float


def section_37b_rows(ds: Dataset, event: Event) -> list[Section37bRow]:
    """One row per attendee of a settled event: side program, travel and hotel, and the gift.
    Hospitality and venue and content are not part of the tax base. Empty when § 37b is off."""
    if event.status != EventStatus.SETTLED or not ds.settings.apply_37b:
        return []
    invs = ds.invitations_for_event(event.id)
    booked = allocation_count(invs, "registered") or event.planned_invites
    fixed, per_head = actual_parts(event)
    side_program = fixed[CostCategory.SIDE_PROGRAM] / booked + per_head[CostCategory.SIDE_PROGRAM]
    rows = []
    for i in invs:
        if i.status != St.ATTENDED:
            continue
        individual = i.actual_individual_eur if i.actual_individual_eur is not None else i.planned_individual_eur
        gift = event.gift_value_eur if i.receives_gift else 0.0
        base = side_program + individual + gift
        rows.append(Section37bRow(ds.guest(i.guest_id), event, side_program, individual, gift, base,
                                  base * ds.settings.flat_tax_rate))
    return sorted(rows, key=lambda r: r.guest.name)


def section_37b_year(ds: Dataset, year: int) -> list[Section37bRow]:
    """The § 37b rows of the year's settled events, by event date and guest name."""
    rows: list[Section37bRow] = []
    for e in sorted(ds.events, key=lambda e: (e.date, e.title)):
        if e.date.year == year:
            rows.extend(section_37b_rows(ds, e))
    return rows


def _comma(amount: float) -> str:
    return f"{amount:.2f}".replace(".", ",")


def notification_text(row: Section37bRow) -> str:
    """The notification to the guest (German), with amounts in decimal comma."""
    title, date = row.event.title, row.event.date
    return (f"Betreff: Pauschalversteuerung nach § 37b EStG – {title}\n\n"
            f"Guten Tag {row.guest.name},\n\n"
            f"für die Zuwendungen, die Sie im Rahmen der Veranstaltung „{title}“ am {date:%d.%m.%Y} erhalten haben "
            f"(Wert: {_comma(row.base_eur)} €), hat die Muster Invest die Einkommensteuer nach § 37b EStG "
            "pauschal übernommen. Sie müssen diese Zuwendung daher nicht selbst versteuern.\n\n"
            "Mit freundlichen Grüßen\n"
            "Muster Invest – Event Management")


# --- annual bank report (R16.2) --------------------------------------------------------------------
BANK_REPORT_DISCLAIMER = ("Contains only benefits provided by Muster Invest. Your institution's register under "
                          "MaComp BT 10 may describe minor non-monetary benefits generically.")


@dataclass(frozen=True)
class BankReportRow:
    guest: Guest
    event: Event
    basis: Basis
    venue_content_eur: float
    hospitality_eur: float
    side_program_eur: float
    individual_eur: float
    gift_eur: float
    total_eur: float
    policy_confirmed: bool | None


def bank_report(ds: Dataset, organisation_id: str, year: int) -> list[BankReportRow]:
    """What Muster Invest provided to the bank's guests at held and settled events of `year`: every
    category (whether or not it counts toward the limit), travel and hotel, and the gift."""
    guests = {g.id: g for g in ds.guests if g.organisation_id == organisation_id}
    rows: list[BankReportRow] = []
    for e in sorted(ds.events, key=lambda e: (e.date, e.title)):
        if e.date.year != year or e.status not in (EventStatus.HELD, EventStatus.SETTLED):
            continue
        invs = ds.invitations_for_event(e.id)
        parts = category_breakdown(e, invs, ds.settings)
        basis = Basis.SETTLED if e.status == EventStatus.SETTLED else Basis.PROVISIONAL
        for i in invs:
            if i.status != St.ATTENDED or i.guest_id not in guests:
                continue
            share = parts[i.guest_id]
            individual = i.actual_individual_eur if i.actual_individual_eur is not None else i.planned_individual_eur
            gift = e.gift_value_eur if i.receives_gift else 0.0
            venue, hospitality, side = (share[CostCategory.VENUE_CONTENT], share[CostCategory.HOSPITALITY],
                                        share[CostCategory.SIDE_PROGRAM])
            rows.append(BankReportRow(guests[i.guest_id], e, basis, venue, hospitality, side, individual, gift,
                                      venue + hospitality + side + individual + gift, i.policy_confirmed))
    return sorted(rows, key=lambda r: (r.event.date, r.event.title, r.guest.name))


def bank_report_annual_totals(rows: list[BankReportRow]) -> list[tuple[Guest, float]]:
    """One entry per guest: the sum of the guest's totals, by guest name."""
    totals: dict[str, float] = {}
    guests: dict[str, Guest] = {}
    for r in rows:
        guests[r.guest.id] = r.guest
        totals[r.guest.id] = totals.get(r.guest.id, 0.0) + r.total_eur
    return sorted(((guests[gid], total) for gid, total in totals.items()), key=lambda t: t[0].name)


def banks_with_attendees(ds: Dataset, year: int) -> list[Organisation]:
    """Organisations with at least one attended guest at a held or settled event of `year`, by name."""
    guest_org = {g.id: g.organisation_id for g in ds.guests}
    ids = {guest_org[i.guest_id] for e in ds.events
           if e.date.year == year and e.status in (EventStatus.HELD, EventStatus.SETTLED)
           for i in ds.invitations_for_event(e.id) if i.status == St.ATTENDED}
    return sorted((o for o in ds.organisations if o.id in ids), key=lambda o: o.name)


def attended_without_confirmation(invs: list[Invitation]) -> list[Invitation]:
    """Attended invitations whose guest has not confirmed that attending complies with the bank's policy."""
    return [i for i in invs if i.status == St.ATTENDED and i.policy_confirmed is not True]
