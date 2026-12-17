"""Post-Event, Guest Selection and Guest Profile pages (Task 13), driven with Streamlit's AppTest."""
import dataclasses
import datetime
from collections import Counter
from pathlib import Path

import openpyxl
import pytest
from streamlit.testing.v1 import AppTest

from eventcomp.approvals import decide, request_approval
from eventcomp.excel_io import read_checkin
from eventcomp.generator import DEMO_EVENT_ID
from eventcomp.ledger import build_ledger, used_budget
from eventcomp.models import Decision, EntryKind, EventPurpose, EventStatus, InvitationStatus as St, Light, Role, Tier
from eventcomp.store import (append_decision, append_request, connect, load_dataset, save_settings, upsert_event,
                             upsert_invitations)
from eventcomp.workflow import SHARE_CAPTION, selection_candidates

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
ROOT = Path(__file__).resolve().parents[2]
POST = str(ROOT / "app/pages/4_Post_Event.py")
SELECT = str(ROOT / "app/pages/5_Guest_Selection.py")
PROFILE = str(ROOT / "app/pages/6_Guest_Profile.py")
TIMEOUT = 30


def db(path):
    return load_dataset(connect(path))


def texts(at) -> str:
    parts = [m.value for m in at.markdown] + [c.value for c in at.caption]
    parts += [x.value for kind in (at.success, at.info, at.warning, at.error) for x in kind]
    return "\n".join(str(p) for p in parts)


# fixtures `demo_db` and `demo_db_with_registrations` live in conftest.py


def checkin_file(tmp_path, files, extra_emails=()) -> Path:
    wb = openpyxl.load_workbook(files["checkin"])
    for email in extra_emails:
        wb.active.append([email])
    out = tmp_path / "checkin.xlsx"
    wb.save(out)
    return out


def write_invoice(tmp_path, rows) -> Path:
    wb = openpyxl.Workbook()
    wb.active.title = "Costs"
    wb.active.append(["Item", "Amount EUR"])
    for row in rows:
        wb.active.append(list(row))
    out = tmp_path / "invoice-categories.xlsx"
    wb.save(out)
    return out


def guest_without_spend(ds):
    """An Employee with no invitation to any event of the demo year: a walk-in starts from zero and,
    at the demo event's share, ends over the Employee limit (higher tiers might not)."""
    year_events = {e.id for e in ds.events if e.date.year == 2026}
    busy = {i.guest_id for i in ds.invitations if i.event_id in year_events}
    return next(g for g in ds.guests if g.id not in busy and g.tier == Tier.EMPLOYEE)


def open_post(event_id=DEMO_EVENT_ID) -> AppTest:
    at = AppTest.from_file(POST, default_timeout=TIMEOUT)
    at.run()
    at.selectbox(key="event").set_value(event_id).run()
    assert not at.exception, at.exception
    return at


def import_checkin(at, path, event_id=DEMO_EVENT_ID) -> AppTest:
    at.file_uploader(key=f"checkin-{event_id}").upload("checkin.xlsx", Path(path).read_bytes(), XLSX).run()
    at.button(key="import_checkin").click().run()
    assert not at.exception, at.exception
    return at


def table_with(at, column):
    frames = [d.value for d in at.dataframe if column in d.value.columns]
    return frames[0] if frames else None


# --- Post-Event --------------------------------------------------------------------------------
def test_post_event_demo_flags_twenty_breaches(demo_db_with_registrations):
    path, _, files = demo_db_with_registrations
    at = import_checkin(open_post(), files["checkin"])
    assert db(path).event(DEMO_EVENT_ID).status == EventStatus.HELD
    assert "20 attended" in texts(at) and "77 no-show" in texts(at)
    breaches = table_with(at, "Cause")
    assert len(breaches) == 20 and set(breaches["Cause"]) == {"low attendance"}


def test_post_event_shows_hospitality_per_attendee(demo_db_held):
    path, ds, _ = demo_db_held
    at = open_post()
    (metric,) = [m for m in at.metric if m.label == "Hospitality per attendee"]
    assert metric.value == "€40.00" and metric.help == "Cap: €60.00 per person (Settings)"  # 0 fixed + 40 per head
    assert not [w for w in at.warning if w.value.startswith("Above the hospitality cap")]
    assert SHARE_CAPTION in texts(at)  # the per-guest totals are Muster Invest's share only
    conn = connect(path)
    upsert_event(conn, dataclasses.replace(db(path).event(DEMO_EVENT_ID), fixed_hospitality_eur=1000.0))
    conn.close()
    at = open_post()
    (metric,) = [m for m in at.metric if m.label == "Hospitality per attendee"]
    assert metric.value == "€90.00"  # 1000 / 20 + 40
    assert "Above the hospitality cap: listed in the Compliance queue." in [w.value for w in at.warning]


def test_post_event_lists_attendees_without_confirmation(demo_db_held):
    path, ds, _ = demo_db_held
    unconfirmed = [i for i in db(path).invitations_for_event(DEMO_EVENT_ID)
                   if i.status == St.ATTENDED and i.policy_confirmed is not True]
    assert unconfirmed  # every tenth registration is left unconfirmed by the simulation
    at = open_post()
    headers = [h.value for h in at.subheader]
    assert f"Attended without a policy confirmation ({len(unconfirmed)})" in headers
    assert "They have not confirmed that attending complies with their bank's gift policy." in texts(at)
    # the breaches table has the same first columns plus Light and more: pick the one with exactly these four
    (table,) = [d.value for d in at.dataframe if list(d.value.columns) == ["Guest", "Email", "Organisation", "Tier"]]
    assert set(table["Email"]) == {ds.guest(i.guest_id).email for i in unconfirmed} and len(table) == len(unconfirmed)


def test_post_event_shows_the_share_caption_even_without_breaches(demo_db_held):
    path, _, _ = demo_db_held
    conn = connect(path)  # split among the registered guests: nobody moves to orange or red
    save_settings(conn, dataclasses.replace(db(path).settings, allocation_method="registered"))
    conn.close()
    at = open_post()
    assert table_with(at, "Cause") is None
    assert "Nobody moved to orange or red because of this event." in [s.value for s in at.success]
    assert table_with(at, "Basis") is not None  # the per-guest ledger table is on the page
    assert SHARE_CAPTION in texts(at)


def test_post_event_has_no_hospitality_metric_before_the_check_in(demo_db):
    at = open_post()
    assert not [m for m in at.metric if m.label == "Hospitality per attendee"]


def test_post_event_same_file_twice_no_duplicates(demo_db_with_registrations):
    path, _, files = demo_db_with_registrations
    at = import_checkin(open_post(), files["checkin"])
    at.button(key="import_checkin").click().run()
    assert not at.exception
    invs = db(path).invitations_for_event(DEMO_EVENT_ID)
    assert len(invs) == 97 and sum(i.status == St.ATTENDED for i in invs) == 20
    assert len(table_with(at, "Cause")) == 20


def test_post_event_add_walk_in_creates_one_attended_invitation(demo_db_with_registrations, tmp_path):
    path, _, files = demo_db_with_registrations
    walker = guest_without_spend(db(path))
    at = import_checkin(open_post(), checkin_file(tmp_path, files, [walker.email]))
    at.button(key=f"walkin-{walker.id}").click().run()
    assert not at.exception
    assert not [b for b in at.button if b.key == f"walkin-{walker.id}"]  # nothing left to click twice
    at.button(key="import_checkin").click().run()                         # and the same file again
    after = db(path)
    mine = [i for i in after.invitations_for_event(DEMO_EVENT_ID) if i.guest_id == walker.id]
    assert [(i.id, i.status) for i in mine] == [(f"walkin-{DEMO_EVENT_ID}-{walker.id}", St.ATTENDED)]
    shares = {x.amount_eur for x in build_ledger(after.events, after.invitations, after.settings)
              if x.event_id == DEMO_EVENT_ID and x.kind == EntryKind.SHARE}
    assert len(shares) == 1 and shares.pop() == pytest.approx(6000 / 21 + 40)  # counted in the split


def test_post_event_breach_cause_column(demo_db_with_registrations, tmp_path):
    path, _, files = demo_db_with_registrations
    current = db(path)
    attendees, _ = read_checkin(files["checkin"], current.guests)
    decliner = current.guest(sorted(attendees)[0])
    (inv,) = [i for i in current.invitations_for_event(DEMO_EVENT_ID) if i.guest_id == decliner.id]
    conn = connect(path)
    upsert_invitations(conn, [dataclasses.replace(inv, status=St.DECLINED)])
    conn.close()
    walker = guest_without_spend(current)
    at = import_checkin(open_post(), checkin_file(tmp_path, files, [walker.email]))
    assert decliner.name in texts(at)  # listed for review: declined but attended
    at.button(key=f"walkin-{walker.id}").click().run()
    causes = dict(zip(table_with(at, "Cause")["Email"], table_with(at, "Cause")["Cause"]))
    assert causes[decliner.email] == "declined but attended"
    assert causes[walker.email] == "attended without registration"
    assert list(causes.values()).count("low attendance") == 19


def test_post_event_invoice_settles_the_event(demo_db_with_registrations):
    path, _, files = demo_db_with_registrations
    at = import_checkin(open_post(), files["checkin"])
    at.file_uploader(key=f"invoice-{DEMO_EVENT_ID}").upload("invoice.xlsx", files["invoice"].read_bytes(), XLSX).run()
    at.button(key="import_invoice").click().run()
    assert not at.exception
    event = db(path).event(DEMO_EVENT_ID)
    assert (event.status, event.actual_fixed_costs_eur, event.actual_per_head_variable_eur) == (
        EventStatus.SETTLED, 5800.0, 38.0)
    entries = table_with(at, "Basis")
    assert set(entries["Basis"]) == {"settled"}
    assert set(entries.loc[entries["Kind"] == "share", "Amount €"]) == {328.0}  # 5800 / 20 + 38


def test_post_event_invoice_with_category_rows_stores_the_categories(demo_db_with_registrations, tmp_path):
    path, _, files = demo_db_with_registrations
    invoice = write_invoice(tmp_path, [("Venue and content", 4800), ("Side program", 1000), ("Hospitality per head", 38)])
    at = import_checkin(open_post(), files["checkin"])
    at.file_uploader(key=f"invoice-{DEMO_EVENT_ID}").upload("invoice.xlsx", invoice.read_bytes(), XLSX).run()
    at.button(key="import_invoice").click().run()
    assert not at.exception and not at.error
    event = db(path).event(DEMO_EVENT_ID)
    assert (event.status, event.actual_fixed_costs_eur, event.actual_per_head_variable_eur) == (
        EventStatus.SETTLED, 5800.0, 38.0)
    assert (event.actual_fixed_hospitality_eur, event.actual_fixed_side_program_eur,
            event.actual_per_head_side_program_eur) == (0.0, 1000.0, 0.0)


def test_post_event_invoice_mixing_totals_and_categories_saves_nothing(demo_db_with_registrations, tmp_path):
    path, _, files = demo_db_with_registrations
    invoice = write_invoice(tmp_path, [("Fixed costs", 5800), ("Side program", 1000), ("Variable per head", 38)])
    at = import_checkin(open_post(), files["checkin"])
    at.file_uploader(key=f"invoice-{DEMO_EVENT_ID}").upload("invoice.xlsx", invoice.read_bytes(), XLSX).run()
    at.button(key="import_invoice").click().run()
    assert not at.exception
    assert any("mixes total rows" in e.value and e.value.endswith("Nothing was saved.") for e in at.error)
    assert db(path).event(DEMO_EVENT_ID).status == EventStatus.HELD


def test_post_event_invoice_for_a_guest_without_invitation_saves_nothing(demo_db_with_registrations, tmp_path):
    path, _, files = demo_db_with_registrations
    stranger = guest_without_spend(db(path))
    wb = openpyxl.load_workbook(files["invoice"])
    ws = wb.create_sheet("Individual")
    ws.append(["Email", "Amount EUR"])
    ws.append([stranger.email, 120])
    invoice = tmp_path / "invoice.xlsx"
    wb.save(invoice)
    at = import_checkin(open_post(), files["checkin"])
    at.file_uploader(key=f"invoice-{DEMO_EVENT_ID}").upload("invoice.xlsx", invoice.read_bytes(), XLSX).run()
    at.button(key="import_invoice").click().run()
    assert not at.exception and at.error
    assert db(path).event(DEMO_EVENT_ID).status == EventStatus.HELD


# --- Guest Selection ---------------------------------------------------------------------------
def test_strategic_pick_without_reason_is_refused(demo_db):
    path, ds, _ = demo_db
    at = AppTest.from_file(SELECT, default_timeout=TIMEOUT)
    at.run()
    at.selectbox(key="event").set_value(DEMO_EVENT_ID)
    for tier in Tier:
        at.number_input(key=f"n-{tier.value}").set_value(2 if tier == Tier.EMPLOYEE else 0)
    at.run()
    rows = selection_candidates(ds, ds.event(DEMO_EVENT_ID), {Tier.EMPLOYEE: 2}, datetime.date.today())
    fair = [r.candidate.guest.id for r in rows if r.fair]
    other = next(r.candidate.guest.id for r in rows if not r.fair)
    at.multiselect[0].set_value(fair + [other]).run()
    at.button(key="create").click().run()
    assert at.error and ds.guest(other).name in at.error[0].value
    assert db(path).invitations_for_event(DEMO_EVENT_ID) == []

    at.checkbox(key=f"strategic-{other}").check()
    at.text_input(key=f"reason-{other}").set_value("Speaker on the panel")
    at.run()
    at.button(key="create").click().run()
    assert not at.exception
    invs = {i.guest_id: i for i in db(path).invitations_for_event(DEMO_EVENT_ID)}
    assert set(invs) == set(fair) | {other}
    assert (invs[other].strategic, invs[other].strategic_reason) == (True, "Speaker on the panel")
    assert not any(invs[g].strategic for g in fair)


def test_guest_selection_shows_the_share_caption_under_the_title(demo_db):
    at = AppTest.from_file(SELECT, default_timeout=TIMEOUT)
    at.run()
    assert not at.exception
    assert SHARE_CAPTION in [c.value for c in at.caption]


def test_guest_selection_waits_for_the_compliance_review(demo_db):
    path, ds, _ = demo_db
    conn = connect(path)
    upsert_event(conn, dataclasses.replace(ds.event(DEMO_EVENT_ID), purpose=EventPurpose.LEISURE,
                                           created_by="Anna Organiser"))
    conn.close()
    at = AppTest.from_file(SELECT, default_timeout=TIMEOUT)
    at.run()
    at.selectbox(key="event").set_value(DEMO_EVENT_ID)
    for tier in Tier:
        at.number_input(key=f"n-{tier.value}").set_value(2 if tier == Tier.EMPLOYEE else 0)
    at.run()
    at.button(key="create").click().run()
    assert [e.value for e in at.error] == ["Compliance must approve this event before invitations can be created: "
                                           "Leisure event. Nothing was saved."]
    assert db(path).invitations_for_event(DEMO_EVENT_ID) == []


# --- Guest Profile -----------------------------------------------------------------------------
def test_guest_profile_totals_equal_ledger_sum(demo_db):
    _, ds, _ = demo_db
    year = datetime.date.today().year
    ledger = build_ledger(ds.events, ds.invitations, ds.settings)
    counts = Counter(x.guest_id for x in ledger if x.year == year)
    gid, n = counts.most_common(1)[0]
    at = AppTest.from_file(PROFILE, default_timeout=TIMEOUT)
    at.run()
    at.text_input(key="search").set_value(ds.guest(gid).email).run()
    assert not at.exception
    entries = table_with(at, "Basis")
    assert len(entries) == n
    (used,) = [m for m in at.metric if m.label.startswith("Used")]
    shown = float(used.value.replace("€", "").replace(",", ""))
    assert shown == pytest.approx(used_budget(gid, year, ledger), abs=0.005)
    assert shown == pytest.approx(entries["Amount €"].sum(), abs=0.01 * n)



def test_guest_profile_shows_gifts_and_breakdown(demo_db):
    _, ds, _ = demo_db
    year = datetime.date.today().year
    ledger = build_ledger(ds.events, ds.invitations, ds.settings)
    gid = Counter(x.guest_id for x in ledger if x.year == year).most_common(1)[0][0]
    at = AppTest.from_file(PROFILE, default_timeout=TIMEOUT)
    at.run()
    at.text_input(key="search").set_value(ds.guest(gid).email).run()
    assert not at.exception
    assert SHARE_CAPTION in texts(at)
    (gifts,) = [m for m in at.metric if m.label == f"Gifts in {year}"]
    assert gifts.help == "The tax deduction for all gifts to this person is lost above €50 per year."
    expected = sum(x.amount_eur for x in ledger if x.guest_id == gid and x.year == year and x.kind == EntryKind.GIFT)
    assert float(gifts.value.replace("€", "").replace(",", "")) == pytest.approx(expected, abs=0.005)
    assert "Cost breakdown" in [s.value for s in at.subheader]
    table = table_with(at, "Venue and content €")
    assert list(table.columns) == ["Event", "Date", "Basis", "Venue and content €", "Hospitality €",
                                   "Side program €", "Gift €", "Travel and hotel €"]
    (used,) = [m for m in at.metric if m.label.startswith("Used")]
    shown = float(used.value.replace("€", "").replace(",", ""))
    assert table.drop(columns=["Event", "Date", "Basis"]).sum().sum() == pytest.approx(shown, abs=0.01 * len(table))


def open_profile(email) -> AppTest:
    at = AppTest.from_file(PROFILE, default_timeout=TIMEOUT)
    at.run()
    at.text_input(key="search").set_value(email).run()
    assert not at.exception
    return at


def test_guest_profile_explains_the_public_office_flag(demo_db):
    _, ds, _ = demo_db
    peter = next(g for g in ds.guests if g.name == "Peter Lang")
    captions = [c.value for c in open_profile(peter.email).caption]
    assert any("Public office holder: invitations need Compliance approval (R14)" in c for c in captions)
    assert not any("Securities advisor" in c for c in captions)


def test_guest_profile_shows_the_securities_advisor_flag(demo_db):
    _, ds, _ = demo_db
    jonas = next(g for g in ds.guests if g.name == "Jonas Albers")
    captions = [c.value for c in open_profile(jonas.email).caption]
    assert any("Securities advisor" in c for c in captions)
    assert not any("Public office holder" in c for c in captions)


def test_guest_profile_shows_no_flags_for_an_ordinary_guest(demo_db):
    _, ds, _ = demo_db
    plain = next(g for g in ds.guests if not g.holds_public_office and not g.is_securities_advisor)
    captions = [c.value for c in open_profile(plain.email).caption]
    assert not any("Public office holder" in c or "Securities advisor" in c for c in captions)


def test_guest_profile_lists_every_decision_on_a_request(demo_db):
    path, ds, _ = demo_db
    guest = ds.guests[0]
    now = datetime.datetime(2026, 12, 1, 9, 0)
    req = request_approval("inv-x", Light.ORANGE, "Speaker", "Anna Organiser", now,
                           event_id=ds.events[0].id, guest_id=guest.id)
    first = decide(req, [], "Tom Teamlead", Role.TEAM_LEAD, Decision.APPROVED, now)
    conn = connect(path)
    append_request(conn, req)
    append_decision(conn, first)
    conn.close()
    at = AppTest.from_file(PROFILE, default_timeout=TIMEOUT)
    at.run()
    at.text_input(key="search").set_value(guest.email).run()
    at.selectbox(key="year").set_value(ds.events[0].date.year).run()
    assert not at.exception
    row = table_with(at, "Requested by").iloc[0]
    assert (row["Decision"], row["Decided by"]) == ("pending", "Team Lead (Tom Teamlead)")
    conn = connect(path)
    append_decision(conn, decide(req, [first], "Cora Compliance", Role.COMPLIANCE, Decision.APPROVED, now))
    conn.close()
    at.run()
    row = table_with(at, "Requested by").iloc[0]
    assert (row["Decision"], row["Decided by"]) == ("approved", "Team Lead (Tom Teamlead); Compliance (Cora Compliance)")


def test_declined_but_attended_survives_a_reload(demo_db_with_registrations):
    # review minor 14: the notice and the cause used to live only in the browser session
    path, _, files = demo_db_with_registrations
    current = db(path)
    attended, _ = read_checkin(files["checkin"], current.guests)
    decliner = current.guest(sorted(attended)[0])
    (inv,) = [i for i in current.invitations_for_event(DEMO_EVENT_ID) if i.guest_id == decliner.id]
    conn = connect(path)
    upsert_invitations(conn, [dataclasses.replace(inv, status=St.DECLINED)])
    conn.close()
    import_checkin(open_post(), files["checkin"])
    fresh = open_post()  # a new browser session
    assert decliner.name in texts(fresh)
    causes = dict(zip(table_with(fresh, "Cause")["Email"], table_with(fresh, "Cause")["Cause"]))
    assert causes[decliner.email] == "declined but attended"
