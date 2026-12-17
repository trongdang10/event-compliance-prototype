"""Main flow pages (Task 12), driven with Streamlit's AppTest against a small generated database."""
import dataclasses
import datetime
import io
import sqlite3
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from eventcomp.excel_io import read_guest_list
from eventcomp.models import Invitation, Tier
from eventcomp.generator import DEMO_EVENT_ID
from eventcomp.models import Event, EventFormat, EventPurpose, EventStatus, InvitationSource, InvitationStatus as St, Light
from eventcomp.approvals import decide, request_approval
from eventcomp.models import Decision, Role
from eventcomp.store import (append_decision, append_request, connect, load_dataset, save_settings, upsert_event,
                             upsert_invitations)
from eventcomp.workflow import check_guest_list

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
ROOT = Path(__file__).resolve().parents[2]
CHECK = str(ROOT / "app/pages/2_Check_Guest_List.py")
APPROVALS = str(ROOT / "app/pages/3_Approvals.py")
EVENTS = str(ROOT / "app/pages/1_Events.py")
DASHBOARD = str(ROOT / "app/Dashboard.py")
TIMEOUT = 30


# fixtures `small` and `demo_db` live in conftest.py


def db(path):
    return load_dataset(connect(path))


def flagged(ds, files):
    """Guest ids of the ORANGE and RED rows in the demo list (computed with the engine)."""
    imported = read_guest_list(files["guest_list"], ds.guests, ds.organisations)
    checked = check_guest_list(ds, ds.event(DEMO_EVENT_ID), imported, datetime.date(2026, 11, 30))
    orange = [c.guest.id for c in checked if c.result.light == Light.ORANGE]
    red = [c.guest.id for c in checked if c.result.light == Light.RED]
    return orange, red


def open_check_page(files, name=None, role=None) -> AppTest:
    at = AppTest.from_file(CHECK, default_timeout=TIMEOUT)
    at.run()
    if name is not None:
        at.text_input(key="user_name").set_value(name)
    if role is not None:
        at.selectbox(key="user_role").set_value(role)
    at.selectbox(key="event").set_value(DEMO_EVENT_ID).run()  # renders this event's uploader
    at.file_uploader(key=f"guest_list-{DEMO_EVENT_ID}").upload("guest_list_hannover.xlsx", files["guest_list"].read_bytes(), XLSX)
    at.run()
    assert not at.exception, at.exception
    return at


def texts(at) -> str:
    parts = [m.value for m in at.markdown] + [c.value for c in at.caption]
    parts += [x.value for kind in (at.success, at.info, at.warning, at.error) for x in kind]
    return "\n".join(str(p) for p in parts)


def test_check_guest_list_shows_two_orange_one_red(demo_db):
    _, _, files = demo_db
    at = open_check_page(files)
    summary = [m.value for m in at.markdown if "orange" in m.value and "red" in m.value]
    assert summary and "2 orange" in summary[0] and "1 red" in summary[0]
    table = at.dataframe[0].value
    assert len(table) == 100
    assert {"Name", "Organisation", "Tier", "Invitations (12 months)", "Used €", "This event €", "Limit €",
            "Light", "Action"} <= set(table.columns)


def test_check_page_shows_the_share_caption_and_the_no_gift_option(demo_db):
    path, ds, files = demo_db
    event = ds.event(DEMO_EVENT_ID)
    imported = read_guest_list(files["guest_list"], ds.guests, ds.organisations)
    target = next(c.guest for c in check_guest_list(ds, event, imported, datetime.date(2026, 11, 30))
                  if c.row.receives_gift and c.result.used_eur + c.result.this_event_eur + 40.0 <= c.result.limit_eur)
    conn = connect(path)  # the target already received a gift of 40 EUR this year
    upsert_event(conn, Event("ev-gifted", "Gifted", datetime.date(2026, 3, 1), "Hamburg", "North",
                             event.host_organisation_id, "digital", EventFormat.REGIONAL, 5, 0.0, 0.0, 40.0,
                             EventStatus.SETTLED, None, 0.0, 0.0))
    upsert_invitations(conn, [Invitation("inv-ev-gifted-t", "ev-gifted", target.id, St.ATTENDED, was_registered=True)])
    conn.close()
    at = open_check_page(files)
    assert ("All totals are Muster Invest's share only: the prototype cannot see benefits from other "
            "providers.") in texts(at)
    table = at.dataframe[0].value
    assert {"Advisor", "Public office", "Over bank limit", "Gift > €50"} <= set(table.columns)
    row = table[table["Name"] == target.name].iloc[0]
    assert row["Gift > €50"] == "yes" and row["Over bank limit"] == ""
    assert "Gift and bank-limit notes" in [s.value for s in at.subheader]
    assert "Gift > €50.00/year: tax deduction lost for all gifts to this person (gifts this year: €65.00)" in texts(at)
    assert ("To stay within a bank's limit you can remove the gift, drop the side program for this guest, "
            "or not invite them. The decision stays with the planner.") in texts(at)
    box = at.checkbox(key=f"nogift-{DEMO_EVENT_ID}-{target.id}")
    box.check().run()
    assert not at.exception
    table = at.dataframe[0].value
    after = table[table["Name"] == target.name].iloc[0]
    assert after["Gift > €50"] == "" and after["This event €"] == pytest.approx(row["This event €"] - 25.0)
    assert "tax deduction lost" not in texts(at)


def test_review_status_caption_is_absent_when_no_review_is_needed(demo_db):
    _, _, files = demo_db
    at = open_check_page(files)
    assert not [c for c in at.caption if c.value.startswith("Compliance review")]


def test_unmatched_and_duplicate_rows_listed(demo_db):
    _, _, files = demo_db
    at = open_check_page(files)
    frames = [d.value for d in at.dataframe]
    unmatched = [f for f in frames if "Reason" in f.columns]
    assert len(unmatched) == 1 and list(unmatched[0]["Email"]) == ["jana.nichtgefunden@no-match.example"]
    assert "Duplicate rows" in texts(at)


def test_flagged_rows_show_a_replacement_and_a_request_button(demo_db):
    path, ds, files = demo_db
    orange, red = flagged(ds, files)
    at = open_check_page(files)
    for gid in orange + red:
        assert at.checkbox(key=f"replace-{gid}") is not None
        assert at.button(key=f"request-{gid}") is not None
    assert "Suggested replacement" in texts(at)


def test_use_replacement_is_not_offered_for_a_flagged_guest_who_is_already_invited(demo_db):
    path, ds, files = demo_db
    orange, red = flagged(ds, files)
    target = orange[0]
    conn = connect(path)
    upsert_invitations(conn, [Invitation(f"inv-{DEMO_EVENT_ID}-{target}", DEMO_EVENT_ID, target, St.INVITED)])
    conn.close()
    at = open_check_page(files)
    assert "Already invited to this event." in texts(at)
    assert not [c for c in at.checkbox if c.key == f"replace-{target}"]
    for gid in orange[1:] + red:  # the other flagged guests still get the offer
        assert at.checkbox(key=f"replace-{gid}") is not None


def test_create_invitations_holds_back_flagged_guests_and_second_import_creates_no_duplicates(demo_db):
    path, ds, files = demo_db
    orange, red = flagged(ds, files)
    at = open_check_page(files)
    at.button(key="create").click().run()
    assert not at.exception
    invs = db(path).invitations_for_event(DEMO_EVENT_ID)
    assert len(invs) == 97 and not {i.guest_id for i in invs} & set(orange + red)
    assert all(i.status == St.INVITED and i.source == InvitationSource.IMPORT and i.light_at_invite for i in invs)
    assert "Waiting for approval (3)" in texts(at)

    again = open_check_page(files)  # the same list imported a second time
    again.button(key="create").click().run()
    assert not again.exception
    assert len(db(path).invitations_for_event(DEMO_EVENT_ID)) == 97
    # review 2026-12-01: a long list of names goes into an expander, not into the message
    assert [i.value for i in again.info if i.value.startswith("Already invited")] == ["Already invited (97)"]
    assert any("97" in e.label for e in again.expander)


def test_replacement_for_the_red_guest_is_invited_instead(demo_db):
    path, ds, files = demo_db
    _, (red,) = flagged(ds, files)
    at = open_check_page(files)
    at.checkbox(key=f"replace-{red}").check().run()
    at.button(key="create").click().run()
    invs = db(path).invitations_for_event(DEMO_EVENT_ID)
    assert len(invs) == 98 and red not in {i.guest_id for i in invs}
    (repl,) = [i for i in invs if i.source == InvitationSource.SUGGESTION]
    assert ds.guest(repl.guest_id).tier == ds.guest(red).tier


def test_a_replaced_guest_is_not_replaced_twice(demo_db):
    # review 2026-12-01: the tick stayed on and every click invited another replacement
    path, ds, files = demo_db
    _, (red,) = flagged(ds, files)
    at = open_check_page(files)
    at.checkbox(key=f"replace-{red}").check().run()
    at.button(key="create").click().run()
    at.button(key="create").click().run()
    assert not at.exception
    (repl,) = [i for i in db(path).invitations_for_event(DEMO_EVENT_ID) if i.source == InvitationSource.SUGGESTION]
    assert repl.replaces_guest_id == red
    assert not [c for c in at.checkbox if c.key == f"replace-{red}"]
    assert f"Replaced by {ds.guest(repl.guest_id).name}" in texts(at)


def test_request_without_reason_is_refused(demo_db):
    path, ds, files = demo_db
    orange, _ = flagged(ds, files)
    at = open_check_page(files)
    at.button(key=f"request-{orange[0]}").click().run()
    assert at.error and "reason" in at.error[0].value.lower()
    assert db(path).requests == []


def request_orange(files, gid, name="Anna Organiser"):
    at = open_check_page(files, name=name)
    at.text_input(key=f"reason-{gid}").set_value("Keynote speaker for the session")
    at.button(key=f"request-{gid}").click().run()
    assert not at.exception
    return at


def test_request_is_confirmed_in_the_guest_card(demo_db):
    # review 2026-12-01: the confirmation at the top of the page was easy to miss
    _, ds, files = demo_db
    orange, _ = flagged(ds, files)
    at = request_orange(files, orange[0])
    assert ("Approval requested by Anna Organiser · 0 of 2 approvals · waiting for Team Lead and Compliance"
            in texts(at))


def test_request_with_a_blank_name_is_refused(demo_db):
    path, ds, files = demo_db
    orange, _ = flagged(ds, files)
    at = open_check_page(files, name="")
    at.text_input(key=f"reason-{orange[0]}").set_value("Panel guest")
    at.button(key=f"request-{orange[0]}").click().run()
    assert at.error and "name" in at.error[0].value.lower()
    assert db(path).requests == []


def test_switching_the_event_clears_the_uploaded_list(demo_db):
    # review 2026-12-01: the Hannover list was re-checked against another event (99 red)
    _, ds, files = demo_db
    other = next(e.id for e in ds.events if e.status == EventStatus.PLANNED and e.id != DEMO_EVENT_ID)
    at = open_check_page(files)
    at.selectbox(key="event").set_value(other).run()
    assert not at.exception
    assert not [m for m in at.markdown if "matched" in m.value]
    assert any("Upload the guest list" in i.value for i in at.info)


def test_requester_cannot_approve_own_request(demo_db):
    path, ds, files = demo_db
    orange, _ = flagged(ds, files)
    request_orange(files, orange[0])
    (req,) = db(path).requests
    assert req.requested_by == "Anna Organiser" and req.light == Light.ORANGE
    assert (req.event_id, req.guest_id) == (DEMO_EVENT_ID, orange[0])  # stored, not parsed from the id

    at = AppTest.from_file(APPROVALS, default_timeout=TIMEOUT)
    at.run()
    at.text_input(key="user_name").set_value("Anna Organiser")
    at.selectbox(key="user_role").set_value("team_lead")
    at.run()
    at.button(key=f"approve-{req.id}").click().run()
    assert at.error and "four-eyes" in at.error[0].value
    assert db(path).decisions == []


def approvals_page(name, role) -> AppTest:
    at = AppTest.from_file(APPROVALS, default_timeout=TIMEOUT)
    at.run()
    at.text_input(key="user_name").set_value(name)
    at.selectbox(key="user_role").set_value(role)
    at.run()
    assert not at.exception, at.exception
    return at


def history_table(at):
    """The History table of the Approvals page (the Compliance queue tab has tables after it)."""
    (table,) = [d.value for d in at.dataframe if "Decided at" in d.value.columns]
    return table


def test_team_lead_then_compliance_clear_the_orange_guest(demo_db):
    path, ds, files = demo_db
    orange, _ = flagged(ds, files)
    request_orange(files, orange[0])
    (req,) = db(path).requests

    at = approvals_page("Tom Teamlead", "team_lead")
    assert "Keynote speaker" in texts(at)
    at.button(key=f"approve-{req.id}").click().run()
    assert not at.exception
    (first,) = db(path).decisions
    assert (first.approver, first.approver_role.value, first.decision.value) == ("Tom Teamlead", "team_lead", "approved")
    history = history_table(at)  # review 2026-12-01: the decision columns come first
    assert list(history.columns[:6]) == ["Guest", "Event", "Light", "Decision", "Decided by", "Role"]

    page = open_check_page(files)  # one of two approvals: the guest still waits
    assert ("Approval requested by Anna Organiser · 1 of 2 approvals · waiting for Compliance") in texts(page)
    page.button(key="create").click().run()
    assert orange[0] not in {i.guest_id for i in db(path).invitations_for_event(DEMO_EVENT_ID)}

    at = approvals_page("Cora Compliance", "compliance")
    assert "Already decided: Team Lead (Tom Teamlead)" in texts(at)
    at.button(key=f"approve-{req.id}").click().run()
    assert not at.exception
    assert [(d.approver, d.approver_role.value) for d in db(path).decisions] == [
        ("Tom Teamlead", "team_lead"), ("Cora Compliance", "compliance")]
    history = history_table(at)  # one row per decision
    assert list(history["Role"]) == ["Team Lead", "Compliance"]

    page = open_check_page(files)
    assert "Approved by Team Lead (Tom Teamlead) and Compliance (Cora Compliance)" in texts(page)
    page.button(key="create").click().run()
    invited = {i.guest_id for i in db(path).invitations_for_event(DEMO_EVENT_ID)}
    assert orange[0] in invited and len(invited) == 98


def test_switching_role_does_not_let_one_person_approve_twice(demo_db):
    path, ds, files = demo_db
    orange, _ = flagged(ds, files)
    request_orange(files, orange[0])
    (req,) = db(path).requests
    at = approvals_page("Tom Teamlead", "team_lead")
    at.button(key=f"approve-{req.id}").click().run()
    at = approvals_page("tom teamlead ", "compliance")  # the same person under the other role
    at.button(key=f"approve-{req.id}").click().run()
    assert at.error and "The same person cannot give both approvals." in at.error[0].value
    assert len(db(path).decisions) == 1


def test_both_roles_see_an_open_request_and_the_organiser_sees_it_once(demo_db):
    path, ds, files = demo_db
    orange, _ = flagged(ds, files)
    request_orange(files, orange[0])
    (req,) = db(path).requests
    for name, role in (("Tom Teamlead", "team_lead"), ("Cora Compliance", "compliance")):
        at = approvals_page(name, role)
        assert at.button(key=f"approve-{req.id}") is not None and "Keynote speaker" in texts(at)
    conn = connect(path)
    append_decision(conn, decide(req, [], "Tom Teamlead", Role.TEAM_LEAD, Decision.APPROVED,
                                 datetime.datetime(2026, 12, 1, 9, 0)))
    conn.close()
    at = approvals_page("Tom Teamlead", "team_lead")  # his part is done: nothing left for the Team Lead
    assert all(b.key != f"approve-{req.id}" for b in at.button)
    assert "Nothing to decide." in [x.value for x in at.success]
    at = approvals_page("Anna Organiser", "organiser")
    (table,) = [d.value for d in at.dataframe if "Waiting for" in d.value.columns]
    assert len(table) == 1
    assert table.iloc[0]["Decided by"] == "Team Lead (Tom Teamlead)" and table.iloc[0]["Waiting for"] == "Compliance"
    assert ("Orange and red cases need two approvals: a Team Lead and Compliance, two different people, "
            "neither of them the requester.") in texts(at)


def test_red_requests_need_a_written_justification(demo_db):
    path, ds, files = demo_db
    _, (red,) = flagged(ds, files)
    at = open_check_page(files)
    assert at.text_area(key=f"reason-{red}").label == "Written justification (at least 20 characters)"
    at.text_area(key=f"reason-{red}").set_value("Speaker")
    at.button(key=f"request-{red}").click().run()
    assert at.error[0].value == "Red cases need a written business justification of at least 20 characters."
    assert db(path).requests == []
    at.text_area(key=f"reason-{red}").set_value("Keynote speaker 2026")
    at.button(key=f"request-{red}").click().run()
    (req,) = db(path).requests
    assert (req.light, req.reason) == (Light.RED, "Keynote speaker 2026")
    assert [r.value for r in req.required_roles] == ["team_lead", "compliance"]
    orange, _ = flagged(ds, files)
    assert at.text_input(key=f"reason-{orange[0]}").label == "Reason for the exception"


def test_no_gift_option_is_not_offered_for_guests_who_are_already_invited(demo_db):
    path, ds, files = demo_db
    event = ds.event(DEMO_EVENT_ID)
    imported = read_guest_list(files["guest_list"], ds.guests, ds.organisations)
    target = next(c.guest for c in check_guest_list(ds, event, imported, datetime.date(2026, 11, 30))
                  if c.row.receives_gift and c.result.light in (Light.GREEN, Light.YELLOW)
                  and c.result.used_eur + c.result.this_event_eur + 40.0 <= c.result.limit_eur)
    conn = connect(path)  # the target already received a gift of 40 EUR this year, so a gift note is shown
    upsert_event(conn, Event("ev-gifted", "Gifted", datetime.date(2026, 3, 1), "Hamburg", "North",
                             event.host_organisation_id, "digital", EventFormat.REGIONAL, 5, 0.0, 0.0, 40.0,
                             EventStatus.SETTLED, None, 0.0, 0.0))
    upsert_invitations(conn, [Invitation("inv-ev-gifted-t", "ev-gifted", target.id, St.ATTENDED, was_registered=True)])
    conn.close()
    key = f"nogift-{DEMO_EVENT_ID}-{target.id}"
    at = open_check_page(files)
    assert at.checkbox(key=key) is not None  # not invited yet: the option is offered
    at.button(key="create").click().run()
    assert target.id in {i.guest_id for i in db(path).invitations_for_event(DEMO_EVENT_ID)}
    assert not [c for c in at.checkbox if c.key == key]
    assert "The gift option applies to new invitations only." in texts(at)
    assert "tax deduction lost" in texts(at)  # the note itself stays


def test_compliance_does_not_see_decided_or_other_requests(demo_db):
    path, ds, files = demo_db
    orange, _ = flagged(ds, files)
    # nothing is requested yet: the only buttons are those of the pending event review (Wine Evening Hamburg)
    first = approvals_page("Cora Compliance", "compliance")
    assert [b.key for b in first.button if not b.key.startswith("review-")] == []
    request_orange(files, orange[0])
    (req,) = db(path).requests
    conn = connect(path)
    append_decision(conn, decide(req, [], "Tom Teamlead", Role.TEAM_LEAD, Decision.REJECTED,
                                 datetime.datetime(2026, 12, 1, 9, 0)))
    conn.close()
    at = approvals_page("Cora Compliance", "compliance")  # rejected: nothing left to decide
    assert all(b.key != f"approve-{req.id}" for b in at.button)
    assert list(history_table(at)["Decision"]) == ["rejected"]  # the history still shows it


def test_hard_block_disables_the_request_button(demo_db):
    path, ds, files = demo_db
    orange, red = flagged(ds, files)
    conn = connect(path)
    save_settings(conn, dataclasses.replace(ds.settings, hard_block=True))
    conn.close()
    at = open_check_page(files)
    for gid in orange + red:
        assert at.button(key=f"request-{gid}").disabled
    assert "hard block" in texts(at).lower()


def test_events_page_lists_events_and_rejects_zero_planned_invites(demo_db):
    path, ds, _ = demo_db
    at = AppTest.from_file(EVENTS, default_timeout=TIMEOUT)
    at.run()
    assert not at.exception
    assert len(at.dataframe[0].value) == len(ds.events)
    at.text_input(key="new_title").set_value("Test Forum")
    at.text_input(key="new_city").set_value("Kiel")
    at.selectbox(key="new_purpose").set_value("training")
    at.number_input(key="new_planned").set_value(0)
    at.button(key="new_submit").click().run()
    assert at.error and any("Planned invites" in e.value for e in at.error)
    assert len(db(path).events) == len(ds.events)


def test_events_page_creates_a_valid_event(demo_db):
    path, ds, _ = demo_db
    at = AppTest.from_file(EVENTS, default_timeout=TIMEOUT)
    at.run()
    at.text_input(key="new_title").set_value("Test Forum")
    at.text_input(key="new_city").set_value("Kiel")
    at.selectbox(key="new_state").set_value("Schleswig-Holstein")
    at.selectbox(key="new_purpose").set_value("product_information")
    at.number_input(key="new_planned").set_value(40)
    at.button(key="new_submit").click().run()
    assert not at.exception and not at.error
    (new,) = [e for e in db(path).events if e.title == "Test Forum"]
    assert (new.city, new.macro_region, new.planned_invites, new.status) == ("Kiel", "North", 40, EventStatus.PLANNED)
    assert (new.purpose, new.created_by) == (EventPurpose.PRODUCT_INFORMATION, "Anna Organiser")
    table = at.dataframe[0].value
    row = table[table["Title"] == "Test Forum"].iloc[0]
    assert (row["Purpose"], row["Review"]) == ("Product information", "—")


def test_events_page_creates_an_event_with_cost_parts(demo_db):
    path, ds, _ = demo_db
    at = AppTest.from_file(EVENTS, default_timeout=TIMEOUT)
    at.run()
    at.text_input(key="new_title").set_value("Parts Forum")
    at.text_input(key="new_city").set_value("Kiel")
    at.selectbox(key="new_purpose").set_value("training")
    at.number_input(key="new_fixed_venue").set_value(3000.0)
    at.number_input(key="new_fixed_hospitality").set_value(200.0)
    at.number_input(key="new_fixed_side").set_value(500.0)
    at.number_input(key="new_per_head_hospitality").set_value(30.0)
    at.number_input(key="new_per_head_side").set_value(10.0)
    at.button(key="new_submit").click().run()
    assert not at.exception and not at.error
    (new,) = [e for e in db(path).events if e.title == "Parts Forum"]
    assert (new.fixed_costs_eur, new.per_head_variable_eur) == (3700.0, 40.0)
    assert (new.fixed_hospitality_eur, new.fixed_side_program_eur, new.per_head_side_program_eur) == (200.0, 500.0, 10.0)
    table = at.dataframe[0].value
    row = table[table["Title"] == "Parts Forum"].iloc[0]
    assert (row["Fixed €"], row["Per head €"]) == (3700.0, 40.0)


def test_events_page_requires_a_purpose(demo_db):
    path, ds, _ = demo_db
    at = AppTest.from_file(EVENTS, default_timeout=TIMEOUT)
    at.run()
    assert at.selectbox(key="new_purpose").value is None
    assert at.selectbox(key="new_purpose").label == "Purpose"
    at.text_input(key="new_title").set_value("No Purpose Forum")
    at.text_input(key="new_city").set_value("Kiel")
    at.button(key="new_submit").click().run()
    assert [e.value for e in at.error] == ["Purpose is required."]
    assert len(db(path).events) == len(ds.events)


def test_leisure_event_shows_its_review_in_the_events_table(demo_db):
    path, ds, _ = demo_db
    at = AppTest.from_file(EVENTS, default_timeout=TIMEOUT)
    at.run()
    at.text_input(key="new_title").set_value("Golf Day")
    at.text_input(key="new_city").set_value("Kiel")
    at.selectbox(key="new_purpose").set_value("leisure")
    at.button(key="new_submit").click().run()
    assert not at.exception and not at.error
    table = at.dataframe[0].value
    row = table[table["Title"] == "Golf Day"].iloc[0]
    assert (row["Purpose"], row["Review"]) == ("Leisure", "pending")


def test_leisure_event_blocks_create_until_compliance_approves(demo_db):
    path, ds, files = demo_db
    conn = connect(path)
    upsert_event(conn, dataclasses.replace(ds.event(DEMO_EVENT_ID), purpose=EventPurpose.LEISURE,
                                           created_by="Anna Organiser"))
    conn.close()
    warning = "Compliance must approve this event before invitations can be created: Leisure event"

    at = open_check_page(files)
    assert at.button(key="create").disabled
    assert warning in [w.value for w in at.warning]
    assert "purpose Leisure" in texts(at)

    # the organiser who created the event cannot review it, even in the Compliance role
    reviews = approvals_page("Anna Organiser", "compliance")
    reviews.text_input(key=f"review-reason-{DEMO_EVENT_ID}").set_value("Fine by me")
    reviews.button(key=f"review-approve-{DEMO_EVENT_ID}").click().run()
    assert reviews.error and reviews.error[0].value == "The person who created the event cannot review it."
    assert db(path).event_reviews == []

    reviews = approvals_page("Cora Compliance", "compliance")
    reviews.button(key=f"review-approve-{DEMO_EVENT_ID}").click().run()  # no reason yet
    assert reviews.error and reviews.error[0].value == "A reason is required."
    reviews.text_input(key=f"review-reason-{DEMO_EVENT_ID}").set_value("Client dinner with a business agenda")
    reviews.button(key=f"review-approve-{DEMO_EVENT_ID}").click().run()
    assert not reviews.exception
    (rev,) = db(path).event_reviews
    assert (rev.event_id, rev.reviewer, rev.reviewer_role, rev.decision, rev.reason) == (
        DEMO_EVENT_ID, "Cora Compliance", Role.COMPLIANCE, Decision.APPROVED, "Client dinner with a business agenda")

    at = open_check_page(files)
    assert not at.button(key="create").disabled
    assert not [w for w in at.warning if w.value.startswith("Compliance must approve")]
    assert "Compliance review: approved" in [c.value for c in at.caption]
    at.button(key="create").click().run()
    assert len(db(path).invitations_for_event(DEMO_EVENT_ID)) == 97


def test_events_table_shows_a_review_only_for_planned_events(demo_db):
    path, ds, _ = demo_db
    leisure = dataclasses.replace(ds.event(DEMO_EVENT_ID), purpose=EventPurpose.LEISURE, created_by="Anna Organiser")
    conn = connect(path)
    upsert_event(conn, leisure)
    upsert_event(conn, dataclasses.replace(leisure, id="ev-held", title="Held Golf", status=EventStatus.HELD))
    upsert_event(conn, dataclasses.replace(leisure, id="ev-settled", title="Settled Golf", status=EventStatus.SETTLED))
    conn.close()
    at = AppTest.from_file(EVENTS, default_timeout=TIMEOUT)
    at.run()
    table = at.dataframe[0].value
    review = dict(zip(table["Title"], table["Review"]))
    assert (review[leisure.title], review["Held Golf"], review["Settled Golf"]) == ("pending", "—", "—")


def test_other_roles_see_event_reviews_read_only(demo_db):
    path, ds, files = demo_db
    conn = connect(path)
    upsert_event(conn, dataclasses.replace(ds.event(DEMO_EVENT_ID), purpose=EventPurpose.LEISURE,
                                           created_by="Anna Organiser"))
    conn.close()
    at = approvals_page("Tom Teamlead", "team_lead")
    assert all(b.key != f"review-approve-{DEMO_EVENT_ID}" for b in at.button)
    table = next(d.value for d in at.dataframe if "Triggers" in d.value.columns)
    rows = {r["Event"]: (r["Triggers"], r["Review"]) for _, r in table.iterrows()}
    assert rows == {
        ds.event(DEMO_EVENT_ID).title: ("Leisure event", "pending"),
        "Wine Evening Hamburg": ("Leisure event; Hospitality €75.00 per person is above the €60.00 cap", "pending")}


def test_simulate_registrations(demo_db):
    path, ds, files = demo_db
    open_check_page(files).button(key="create").click().run()
    at = AppTest.from_file(EVENTS, default_timeout=TIMEOUT)
    at.run()
    at.selectbox(key="simulate_event").set_value(DEMO_EVENT_ID)
    at.button(key="simulate").click().run()
    assert not at.exception
    invs = db(path).invitations_for_event(DEMO_EVENT_ID)
    assert len(invs) == 97 and all(i.status == St.REGISTERED and i.was_registered for i in invs)
    table = at.dataframe[0].value  # review 2026-12-01: the registrations are visible in the events table
    assert table.loc[table["Title"] == ds.event(DEMO_EVENT_ID).title, "Registered"].tolist() == [97]


def test_small_event_warning_shows_the_cost_per_guest_with_the_gift(demo_db):
    # review example: 8 planned, fixed 400, variable 40, gift 25 -> lights use 400 / 7.2 + 65
    path, ds, _ = demo_db
    conn = connect(path)
    upsert_event(conn, Event("ev-small", "Roundtable Frankfurt", datetime.date(2026, 12, 15), "Frankfurt am Main",
                             "Central", ds.organisations[0].id, ds.events[0].topic, EventFormat.NATIONAL, 8,
                             400.0, 40.0, 25.0))
    conn.close()
    at = AppTest.from_file(CHECK, default_timeout=TIMEOUT)
    at.run()
    at.selectbox(key="event").set_value("ev-small").run()
    (warning,) = at.warning
    assert "€120.56" in warning.value and "€115.00" in warning.value and "gift" in warning.value


def test_download_checked_list(demo_db):
    _, _, files = demo_db
    at = open_check_page(files)
    assert any("Download" in b.label for b in at.get("download_button"))


def test_dashboard_runs(demo_db):
    at = AppTest.from_file(DASHBOARD, default_timeout=TIMEOUT)
    at.run()
    assert not at.exception and at.title



def test_an_orange_approval_does_not_cover_a_guest_who_is_now_red(demo_db):
    # review 2026-12-01: the card showed "Approved" and offered no way to ask Compliance
    path, ds, files = demo_db
    _, (red,) = flagged(ds, files)
    now = datetime.datetime(2026, 12, 1, 9, 0)
    req = request_approval(f"inv-{DEMO_EVENT_ID}-{red}", Light.ORANGE, "Speaker", "Anna Organiser", now)
    conn = connect(path)
    append_request(conn, req)
    first = decide(req, [], "Tom Teamlead", Role.TEAM_LEAD, Decision.APPROVED, now)
    append_decision(conn, first)
    append_decision(conn, decide(req, [first], "Cora Compliance", Role.COMPLIANCE, Decision.APPROVED, now))
    conn.close()
    at = open_check_page(files)
    assert ("Approved as orange, but the guest is now red: a new request with a written justification is needed"
            in texts(at))
    assert not at.button(key=f"request-{red}").disabled



def test_one_guest_event_warning_says_n_a_instead_of_infinity(demo_db):
    # review minor 8: "€inf if 1 is missing (+inf%)"
    path, ds, _ = demo_db
    conn = connect(path)
    upsert_event(conn, Event("ev-one", "Board Dinner", datetime.date(2026, 12, 16), "Frankfurt am Main", "Central",
                             ds.organisations[0].id, ds.events[0].topic, EventFormat.NATIONAL, 1, 400.0, 40.0, 25.0))
    conn.close()
    at = AppTest.from_file(CHECK, default_timeout=TIMEOUT)
    at.run()
    at.selectbox(key="event").set_value("ev-one").run()
    (warning,) = at.warning
    assert "inf" not in warning.value and "n/a" in warning.value


def test_requests_that_are_no_longer_needed_leave_the_queue(demo_db):
    # review minor 15: the red guest's request stayed pending after the guest was replaced
    path, ds, files = demo_db
    _, (red,) = flagged(ds, files)
    at = open_check_page(files)
    at.text_area(key=f"reason-{red}").set_value("Board member of the host bank")
    at.button(key=f"request-{red}").click().run()
    at.checkbox(key=f"replace-{red}").check().run()
    at.button(key="create").click().run()
    approvals = AppTest.from_file(APPROVALS, default_timeout=TIMEOUT)
    approvals.run()
    approvals.text_input(key="user_name").set_value("Cora Compliance")
    approvals.selectbox(key="user_role").set_value("compliance")
    approvals.run()
    assert not approvals.exception
    assert "Nothing to decide." in texts(approvals)
    assert any("No longer needed (1)" in s.value for s in approvals.subheader)


def test_old_database_shows_how_to_regenerate(tmp_path, monkeypatch):
    path = tmp_path / "old.sqlite"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE approval_requests (id TEXT PRIMARY KEY, invitation_id TEXT, light TEXT, reason TEXT, "
                "requested_by TEXT, required_role TEXT, created_at TEXT)")
    old.close()
    monkeypatch.setenv("EVENTCOMP_DB", str(path))
    at = AppTest.from_file(DASHBOARD, default_timeout=TIMEOUT)
    at.run()
    assert not at.exception, at.exception
    assert any("--fresh" in e.value for e in at.error)
