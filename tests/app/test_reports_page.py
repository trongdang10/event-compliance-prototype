"""Reports page (Task 13), driven with Streamlit's AppTest."""
import dataclasses
from pathlib import Path

from streamlit.testing.v1 import AppTest

from eventcomp.excel_io import read_invoice
from eventcomp.generator import DEMO_EVENT_ID
from eventcomp.models import EventStatus, InvitationStatus as St
from eventcomp.postevent import apply_invoice
from eventcomp.workflow import SHARE_CAPTION
from eventcomp.reports import BANK_REPORT_DISCLAIMER, banks_with_attendees, section_37b_rows
from eventcomp.store import connect, load_dataset, upsert_event, upsert_invitations

ROOT = Path(__file__).resolve().parents[2]
REPORTS = str(ROOT / "app/pages/9_Reports.py")
TIMEOUT = 60


def settle_demo_event(path, files):
    conn = connect(path)
    ds = load_dataset(conn)
    invoice = read_invoice(files["invoice"])
    event, invs = apply_invoice(ds.event(DEMO_EVENT_ID), ds.invitations_for_event(DEMO_EVENT_ID), invoice.fixed_eur,
                                invoice.variable_eur, None, settings=ds.settings)
    upsert_event(conn, event)
    upsert_invitations(conn, invs)
    conn.close()
    return load_dataset(connect(path))


def tables_with(at, column):
    return [d.value for d in at.dataframe if column in d.value.columns]


def test_reports_page_shows_the_37b_list_and_download(demo_db_held):
    path, _, files = demo_db_held
    ds = settle_demo_event(path, files)
    at = AppTest.from_file(REPORTS, default_timeout=TIMEOUT)
    at.run()
    assert not at.exception, at.exception
    assert SHARE_CAPTION in [c.value for c in at.caption]  # covers both tabs: the totals are per guest
    assert len(tables_with(at, "Flat-rate tax estimate €")[0]) > 20  # the whole year: demo event and settled history
    at.selectbox(key="r37b_event").set_value(DEMO_EVENT_ID).run()
    (table,) = tables_with(at, "Flat-rate tax estimate €")
    expected = section_37b_rows(ds, ds.event(DEMO_EVENT_ID))
    assert len(table) == len(expected) == 20
    assert set(table["Base €"]) == {round(expected[0].base_eur, 2)}
    assert at.selectbox(key="r37b_event").options[0] == "All settled events in 2026"
    captions = [c.value for c in at.caption]
    assert "The tax figure is an estimate: solidarity surcharge and church tax are not included." in captions
    assert "Prototype: check the notification text with the tax department before sending." in captions
    assert any(b.label == "Download § 37b list (Excel)" for b in at.get("download_button"))


def test_reports_page_shows_a_bank_report(demo_db_held):
    path, _, files = demo_db_held
    ds = settle_demo_event(path, files)
    at = AppTest.from_file(REPORTS, default_timeout=TIMEOUT)
    at.run()
    banks = banks_with_attendees(ds, 2026)
    assert at.selectbox(key="bank_report_org").options == [b.name for b in banks]
    demo_guest = next(i.guest_id for i in ds.invitations_for_event(DEMO_EVENT_ID) if i.status == St.ATTENDED)
    at.selectbox(key="bank_report_org").set_value(ds.guest(demo_guest).organisation_id).run()
    assert BANK_REPORT_DISCLAIMER in [c.value for c in at.caption]
    (benefits,) = tables_with(at, "Venue and content €")
    (totals,) = [t for t in tables_with(at, "Total €") if "Event" not in t.columns]
    assert ds.event(DEMO_EVENT_ID).title in set(benefits["Event"])
    assert ds.guest(demo_guest).name in set(totals["Guest"])
    assert len(totals) == len(benefits.drop_duplicates("Guest"))
    assert any(b.label == "Download bank report (Excel)" for b in at.get("download_button"))


def test_reports_page_without_settled_events(demo_db):
    path, ds, _ = demo_db
    conn = connect(path)
    for e in ds.events:
        upsert_event(conn, dataclasses.replace(e, status=EventStatus.PLANNED))
    conn.close()
    at = AppTest.from_file(REPORTS, default_timeout=TIMEOUT)
    at.run()
    assert not at.exception, at.exception
    assert "No event of 2026 is settled yet: the list is built from the invoiced costs." in [i.value for i in at.info]
    assert tables_with(at, "Flat-rate tax estimate €") == []
