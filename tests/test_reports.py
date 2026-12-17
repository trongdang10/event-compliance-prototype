import dataclasses
import datetime

import pytest

from eventcomp.models import (Dataset, Event, EventFormat, EventStatus, Guest, Invitation, InvitationStatus as St,
                              Organisation, OrgType, Tier)
from eventcomp.reports import notification_text, section_37b_rows, section_37b_year
from eventcomp.settings import default_settings

ORG = Organisation("bank-1", "Regionalbank Elbe-Nord eG", OrgType.BANK, "Hamburg", "Hamburg", "North")
SETTLED = Event("e1", "Forum Hannover", datetime.date(2026, 12, 10), "Hannover", "North", "bank-1", "digital",
                EventFormat.REGIONAL, 100, 6000.0, 40.0, 25.0, EventStatus.SETTLED, None, 5800.0, 38.0,
                fixed_side_program_eur=1000.0, actual_fixed_hospitality_eur=0.0, actual_fixed_side_program_eur=1000.0,
                actual_per_head_side_program_eur=0.0)


def guest(n: int) -> Guest:
    return Guest(f"g{n:03d}", f"Guest {n:03d}", f"g{n}@bank.example", "bank-1", Tier.EMPLOYEE, "North")


def invitations(event_id: str = "e1", registered: int = 100, attended: int = 20, **kw) -> list[Invitation]:
    return [Invitation(f"{event_id}-{n}", event_id, guest(n).id, St.ATTENDED if n < attended else St.REGISTERED, **kw)
            for n in range(registered)]


def dataset(events=(SETTLED,), invs=None, settings=None) -> Dataset:
    invs = invitations() if invs is None else invs
    return Dataset([ORG], [guest(n) for n in range(100)], list(events), invs, [], [], settings or default_settings())


def test_section_37b_rows_for_a_settled_event():
    # 100 registered, 20 attended; invoiced fixed side program 1000, hospitality per head 38, gift 25
    rows = section_37b_rows(dataset(), SETTLED)
    assert len(rows) == 20
    assert {(r.side_program_eur, r.gift_eur, r.base_eur, round(r.tax_estimate_eur, 2)) for r in rows} == {(10.0, 25.0, 35.0, 10.5)}
    assert [r.guest.name for r in rows] == sorted(r.guest.name for r in rows)


def test_section_37b_is_empty_when_switched_off_or_not_settled():
    off = dataclasses.replace(default_settings(), apply_37b=False)
    assert section_37b_rows(dataset(settings=off), SETTLED) == []
    held = dataclasses.replace(SETTLED, status=EventStatus.HELD)
    assert section_37b_rows(dataset(events=[held]), held) == []


def test_travel_counts_even_when_not_counted_toward_the_limit():
    s = dataclasses.replace(default_settings(), count_individual_costs=False)
    invs = invitations(planned_individual_eur=50.0)
    invs[0] = dataclasses.replace(invs[0], actual_individual_eur=80.0)
    rows = section_37b_rows(dataset(invs=invs, settings=s), SETTLED)
    assert (rows[0].individual_eur, rows[0].base_eur) == (80.0, 115.0)
    assert (rows[1].individual_eur, rows[1].base_eur) == (50.0, 85.0)


def test_a_guest_without_a_gift_has_no_gift_in_the_base():
    invs = invitations(receives_gift=False)
    assert {r.base_eur for r in section_37b_rows(dataset(invs=invs), SETTLED)} == {10.0}


def test_booked_seats_fall_back_to_planned_invites_without_registrations():
    invs = [Invitation("i", "e1", "g000", St.ATTENDED)]
    # the one attendee counts as booked: 1000 / 1, not / 100
    assert section_37b_rows(dataset(invs=invs), SETTLED)[0].side_program_eur == 1000.0
    assert section_37b_rows(dataset(invs=[Invitation("i", "e1", "g000", St.DECLINED)]), SETTLED) == []


def test_section_37b_year_lists_settled_events_by_date():
    later = dataclasses.replace(SETTLED, id="e2", title="Later", date=datetime.date(2026, 12, 20))
    earlier = dataclasses.replace(SETTLED, id="e0", title="Earlier", date=datetime.date(2026, 3, 1))
    other_year = dataclasses.replace(SETTLED, id="e9", title="Last year", date=datetime.date(2025, 3, 1))
    invs = invitations("e1", attended=1) + invitations("e2", attended=1) + invitations("e0", attended=1) \
        + invitations("e9", attended=1)
    rows = section_37b_year(dataset(events=[later, SETTLED, other_year, earlier], invs=invs), 2026)
    assert [r.event.title for r in rows] == ["Earlier", "Forum Hannover", "Later"]


def test_notification_text():
    row = section_37b_rows(dataset(), SETTLED)[0]
    text = notification_text(row)
    assert "§ 37b EStG" in text and "(Wert: 35,00 €)" in text and "am 10.12.2026" in text
    assert text == ("Betreff: Pauschalversteuerung nach § 37b EStG – Forum Hannover\n\n"
                    "Guten Tag Guest 000,\n\n"
                    "für die Zuwendungen, die Sie im Rahmen der Veranstaltung „Forum Hannover“ am 10.12.2026 erhalten "
                    "haben (Wert: 35,00 €), hat die Muster Invest die Einkommensteuer nach § 37b EStG pauschal "
                    "übernommen. Sie müssen diese Zuwendung daher nicht selbst versteuern.\n\n"
                    "Mit freundlichen Grüßen\n"
                    "Muster Invest – Event Management")


# --- bank report (R16.2) -------------------------------------------------------------------------
from eventcomp.ledger import build_ledger
from eventcomp.models import EntryKind, Organisation as Org
from eventcomp.reports import (BANK_REPORT_DISCLAIMER, attended_without_confirmation, bank_report,
                               bank_report_annual_totals, banks_with_attendees)
from eventcomp.models import Basis

ORG2 = Org("bank-2", "Partnerbank Isar-Süd eG", OrgType.BANK, "Munich", "Bavaria", "South")


def two_bank_dataset(method: str = "registered") -> Dataset:
    guests = [guest(n) for n in range(100)]
    guests[1] = dataclasses.replace(guests[1], organisation_id="bank-2")
    later = dataclasses.replace(SETTLED, id="e2", title="Later", date=datetime.date(2026, 12, 20), status=EventStatus.HELD)
    invs = invitations("e1", attended=3) + invitations("e2", attended=3)
    invs[0] = dataclasses.replace(invs[0], policy_confirmed=True)
    invs[2] = dataclasses.replace(invs[2], actual_individual_eur=80.0)
    return Dataset([ORG, ORG2], guests, [SETTLED, later], invs, [], [],
                   dataclasses.replace(default_settings(), allocation_method=method))


def test_bank_report_rows_and_totals():
    ds = two_bank_dataset()
    rows = bank_report(ds, "bank-1", 2026)
    assert [(r.event.title, r.guest.name) for r in rows] == [
        ("Forum Hannover", "Guest 000"), ("Forum Hannover", "Guest 002"), ("Later", "Guest 000"), ("Later", "Guest 002")]
    first = rows[0]
    assert first.basis == Basis.SETTLED and rows[2].basis == Basis.PROVISIONAL
    # settled, 100 booked seats: fixed 5800 = 4800 venue + 1000 side program; per head 38 hospitality
    assert (first.venue_content_eur, first.hospitality_eur, first.side_program_eur) == (48.0, 38.0, 10.0)
    assert (first.individual_eur, first.gift_eur, first.total_eur, first.policy_confirmed) == (0.0, 25.0, 121.0, True)
    assert rows[1].individual_eur == 80.0 and rows[1].total_eur == 201.0 and rows[1].policy_confirmed is None
    assert bank_report(ds, "bank-1", 2025) == []


@pytest.mark.parametrize("settings_method", [None, "registered"])
def test_bank_report_totals_equal_the_ledger(settings_method):
    # None: the default settings (split among the attendees)
    ds = two_bank_dataset(settings_method) if settings_method else dataclasses.replace(
        two_bank_dataset(), settings=default_settings())
    rows = bank_report(ds, "bank-1", 2026)
    assert len(rows) == 4
    ledger = build_ledger(ds.events, ds.invitations, ds.settings)
    for r in rows:
        mine = sum(x.amount_eur for x in ledger if x.guest_id == r.guest.id and x.event_id == r.event.id
                   and x.kind in (EntryKind.SHARE, EntryKind.GIFT, EntryKind.INDIVIDUAL))
        assert r.total_eur == pytest.approx(mine)


def test_bank_report_annual_totals_are_per_guest():
    rows = bank_report(two_bank_dataset(), "bank-1", 2026)
    totals = bank_report_annual_totals(rows)
    assert [(g.name, round(t, 2)) for g, t in totals] == [("Guest 000", round(rows[0].total_eur + rows[2].total_eur, 2)),
                                                           ("Guest 002", round(rows[1].total_eur + rows[3].total_eur, 2))]


def test_banks_with_attendees():
    ds = two_bank_dataset()
    assert [o.name for o in banks_with_attendees(ds, 2026)] == ["Partnerbank Isar-Süd eG", "Regionalbank Elbe-Nord eG"]
    assert banks_with_attendees(ds, 2025) == []
    planned = dataclasses.replace(ds, events=[dataclasses.replace(e, status=EventStatus.PLANNED) for e in ds.events])
    assert banks_with_attendees(planned, 2026) == []


def test_disclaimer_text():
    assert BANK_REPORT_DISCLAIMER == ("Contains only benefits provided by Muster Invest. Your institution's register "
                                      "under MaComp BT 10 may describe minor non-monetary benefits generically.")


def test_attended_without_confirmation():
    invs = [Invitation("a", "e", "g1", St.ATTENDED, policy_confirmed=True), Invitation("b", "e", "g2", St.ATTENDED),
            Invitation("c", "e", "g3", St.ATTENDED, policy_confirmed=False), Invitation("d", "e", "g4", St.NO_SHOW)]
    assert [i.id for i in attended_without_confirmation(invs)] == ["b", "c"]
