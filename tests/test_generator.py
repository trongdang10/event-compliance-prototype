import collections
import datetime
import math
import sqlite3

import openpyxl
import pytest

from eventcomp.excel_io import read_checkin, read_guest_list, read_invoice
from eventcomp.generator import (DEMO_EVENT_ID, DEMO_HOST_NAME, DEMO_LEISURE_EVENT_ID, DEMO_PRIOR_RECEPTION_ID,
                                 generate, main, write_demo_files)
from eventcomp.ledger import build_ledger
from eventcomp.lights import PUBLIC_OFFICE_REASON, light_for_invitation
from eventcomp.models import (ApprovalDecision, ApprovalRequest, Decision, EventReview, EventFormat, EventPurpose, EventStatus, Invitation,
                              InvitationStatus as St, Light, OrgType, Role, Tier)
from eventcomp.postevent import apply_checkin, retroactive_breaches
from eventcomp.regions import MACRO_REGIONS
from eventcomp.review import reviewable_events, review_triggers
from eventcomp.settings import BankLimit
from eventcomp.store import (SchemaOutdatedError, append_decision, append_event_review, append_request, connect,
                             load_dataset)
from eventcomp.workflow import check_guest_list

TODAY = datetime.date(2026, 11, 30)


@pytest.fixture(scope="module")
def full():
    return generate(42)


@pytest.fixture(scope="module")
def small():
    return generate(42, scale=0.1)


@pytest.fixture(scope="module")
def full_files(full, tmp_path_factory):
    return write_demo_files(full, tmp_path_factory.mktemp("demo"))


@pytest.fixture(scope="module")
def small_files(small, tmp_path_factory):
    return write_demo_files(small, tmp_path_factory.mktemp("demo_small"))


def test_same_seed_same_dataset(small):
    assert generate(42, scale=0.1) == small


def test_different_seed_different_dataset(small):
    assert generate(7, scale=0.1).guests != small.guests


def test_volumes_and_all_states_present(full):
    banks = [o for o in full.organisations if o.type == OrgType.BANK]
    assert 550 <= len(banks) <= 650
    assert {o.federal_state for o in banks} == {s for states in MACRO_REGIONS.values() for s in states}
    assert [o.city for o in full.organisations if o.type == OrgType.HOST_COMPANY] == ["Frankfurt"]
    assert sum(o.type == OrgType.PARTNER for o in full.organisations) == 0
    assert 3500 <= len(full.guests) <= 4500
    by_year = collections.Counter(e.date.year for e in full.events if e.id != DEMO_EVENT_ID)
    assert 400 <= by_year[2025] <= 500 and 450 <= by_year[2026] <= 550


def test_tier_mix(full):
    counts = collections.Counter(g.tier for g in full.guests)
    share = {t: counts[t] / len(full.guests) for t in Tier}
    assert 0.65 <= share[Tier.EMPLOYEE] <= 0.75 and 0.16 <= share[Tier.TEAM_LEAD] <= 0.24
    assert 0.05 <= share[Tier.MANAGER] <= 0.11 and 0.01 <= share[Tier.BOARD] <= 0.04


def test_no_real_bank_names(full):
    real = ["Hamburger Regionalbank", "Berliner Regionalbank", "Frankfurter Regionalbank", "Regionalbank Mittelhessen",
            "Münchner Bank", "Regionalbank Stuttgart", "Partnerbank München", "Regionalbank Köln Bonn",
            "Dortmunder Regionalbank", "Regionalbank Mittelhessen", "Kieler Regionalbank"]
    banks = [o.name for o in full.organisations if o.type == OrgType.BANK]
    assert not [n for n in banks if any(r in n for r in real)]
    assert all(n.endswith(" eG") and n.startswith(("Regionalbank ", "Partnerbank ")) for n in banks)
    assert len(set(banks)) == len(banks)
    assert DEMO_HOST_NAME in banks


def test_emails_are_unique_and_fictional(full):
    emails = [g.email for g in full.guests]
    assert len(set(emails)) == len(emails)
    assert all(e == e.lower() and e.endswith(".example") for e in emails)


def test_history_is_skewed(full):
    counts = collections.Counter(i.guest_id for i in full.invitations)
    for tier in Tier:
        values = sorted((counts[g.id] for g in full.guests if g.tier == tier), reverse=True)
        top = values[:math.ceil(len(values) * 0.1)]
        assert sum(top) / sum(values) >= 0.35, tier


def test_statuses_follow_the_date(full):
    for e in full.events:
        if e.id == DEMO_EVENT_ID:
            continue
        if e.date < TODAY:
            assert e.status == EventStatus.SETTLED
            assert e.actual_fixed_costs_eur is not None and e.actual_per_head_variable_eur is not None
        else:
            assert e.status == EventStatus.PLANNED and e.actual_fixed_costs_eur is None
    planned_ids = {e.id for e in full.events if e.status == EventStatus.PLANNED}
    planned_statuses = {i.status for i in full.invitations if i.event_id in planned_ids}
    assert St.REGISTERED in planned_statuses and planned_statuses <= {St.INVITED, St.REGISTERED, St.DECLINED}


def test_some_events_have_very_low_attendance(full):
    by_event = collections.defaultdict(list)
    for i in full.invitations:
        by_event[i.event_id].append(i)
    settled = [e for e in full.events if e.status == EventStatus.SETTLED and e.planned_invites >= 10]
    rates = [sum(i.status == St.ATTENDED for i in by_event[e.id]) / len(by_event[e.id]) for e in settled]
    assert sum(r < 0.40 for r in rates) >= 5


def test_national_events_are_small_with_travel_costs(full):
    events = [e for e in full.events if e.id != DEMO_EVENT_ID]
    national = [e for e in events if e.format == EventFormat.NATIONAL]
    assert 0.07 <= len(national) / len(events) <= 0.13
    by_event = collections.defaultdict(list)
    for i in full.invitations:
        by_event[i.event_id].append(i)
    for e in national:
        assert 5 <= e.planned_invites <= 7 and 5 <= len(by_event[e.id]) <= 7
        assert all(i.planned_individual_eur > 0 for i in by_event[e.id])
        assert len({full.guest(i.guest_id).macro_region for i in by_event[e.id]}) >= 2


def test_one_invitation_per_event_and_guest_and_registration_history(full):
    assert len({(i.event_id, i.guest_id) for i in full.invitations}) == len(full.invitations)
    build_ledger(full.events, full.invitations, full.settings)  # raises on duplicates
    assert all(i.was_registered for i in full.invitations if i.status in (St.ATTENDED, St.NO_SHOW, St.REGISTERED))
    guest_ids = {g.id for g in full.guests}
    event_ids = {e.id for e in full.events}
    assert all(i.guest_id in guest_ids and i.event_id in event_ids for i in full.invitations)


def test_status_quo_has_guests_over_their_limit(full):
    from eventcomp.lights import light_for_total
    ledger = build_ledger(full.events, full.invitations, full.settings)
    lights = collections.Counter(light_for_total(g, 2026, ledger, full.settings) for g in full.guests)
    assert lights[Light.RED] > 0 and lights[Light.GREEN] > len(full.guests) / 2


def test_demo_event(full):
    e = full.event(DEMO_EVENT_ID)
    assert (e.title, e.city, e.macro_region, e.date) == (
        "Digitalisation Forum Hannover", "Hannover", "North", datetime.date(2026, 12, 10))
    assert full.org(e.host_organisation_id).name == DEMO_HOST_NAME
    assert full.org(e.host_organisation_id).city == "Hamburg"
    assert (e.planned_invites, e.fixed_costs_eur, e.per_head_variable_eur, e.gift_value_eur) == (100, 6000, 40, 25)
    assert e.status == EventStatus.PLANNED and e.format == EventFormat.REGIONAL
    assert full.invitations_for_event(DEMO_EVENT_ID) == []


def check_demo_list(ds, files):
    imported = read_guest_list(files["guest_list"], ds.guests, ds.organisations)
    ledger = build_ledger(ds.events, ds.invitations, ds.settings)
    event = ds.event(DEMO_EVENT_ID)
    lights = collections.Counter()
    for m in imported.matched:
        inv = Invitation(f"x-{m.guest.id}", DEMO_EVENT_ID, m.guest.id, St.INVITED, receives_gift=m.receives_gift,
                         planned_individual_eur=m.travel_cost_eur)
        lights[light_for_invitation(m.guest, event, inv, ledger, ds.settings).light] += 1
    return imported, lights


@pytest.mark.parametrize("which", ["full", "small"])
def test_demo_guests_land_in_orange_orange_red(which, request):
    ds = request.getfixturevalue(which)
    files = request.getfixturevalue(f"{which}_files")
    assert openpyxl.load_workbook(files["guest_list"]).active.max_row == 103  # header + 102 rows
    imported, lights = check_demo_list(ds, files)
    assert len(imported.matched) == 100 and len(imported.unmatched) == 1 and len(imported.duplicate_rows) == 1
    assert lights[Light.ORANGE] == 2 and lights[Light.RED] == 1
    assert lights[Light.GREEN] + lights[Light.YELLOW] == 97
    assert all(m.guest.tier == Tier.EMPLOYEE for m in imported.matched)
    host = ds.event(DEMO_EVENT_ID).host_organisation_id
    assert all(m.guest.organisation_id == host or m.guest.macro_region == "North" for m in imported.matched)


@pytest.mark.parametrize("which", ["full", "small"])
def test_demo_checkin_turns_every_attendee_red(which, request):
    ds = request.getfixturevalue(which)
    files = request.getfixturevalue(f"{which}_files")
    imported, _ = check_demo_list(ds, files)
    event = ds.event(DEMO_EVENT_ID)
    invs = [Invitation(f"i-{m.guest.id}", DEMO_EVENT_ID, m.guest.id, St.REGISTERED) for m in imported.matched]
    others = ds.invitations
    before = build_ledger(ds.events, others + invs, ds.settings)
    ids, unmatched = read_checkin(files["checkin"], ds.guests)
    assert len(ids) == 20 and unmatched == []
    r = apply_checkin(event, invs, ids)
    after = build_ledger([r.event if e.id == DEMO_EVENT_ID else e for e in ds.events], others + r.invitations,
                         ds.settings)
    breaches = retroactive_breaches(DEMO_EVENT_ID, 2026, ds.guests, before, after, ds.settings)
    assert len(breaches) == 20 and {b.light_after for b in breaches} == {Light.RED}
    assert {b.light_before for b in breaches} <= {Light.GREEN, Light.YELLOW}


def test_demo_invoice_has_category_rows(full_files):
    invoice = read_invoice(full_files["invoice"])
    assert (invoice.fixed_eur, invoice.variable_eur, invoice.individual_by_email) == (5800.0, 38.0, None)
    assert {c.value: v for c, v in invoice.fixed_by_category.items()} == {
        "venue_content": 4800.0, "hospitality": 0.0, "side_program": 1000.0}
    assert {c.value: v for c, v in invoice.per_head_by_category.items()} == {
        "venue_content": 0.0, "hospitality": 38.0, "side_program": 0.0}


def test_hannover_event_is_a_mixed_event_with_a_side_program(full):
    e = full.event(DEMO_EVENT_ID)
    assert (e.purpose, e.created_by, e.fixed_side_program_eur) == (EventPurpose.MIXED, "Anna Organiser", 1000.0)
    assert (e.fixed_costs_eur, e.per_head_variable_eur, e.gift_value_eur) == (6000.0, 40.0, 25.0)
    assert review_triggers(e, full.settings) == []


@pytest.mark.parametrize("which", ["full", "small"])
def test_hamburg_list_shows_the_new_rules(which, request):
    ds, files = request.getfixturevalue(which), request.getfixturevalue(f"{which}_files")
    imported = read_guest_list(files["guest_list_hamburg"], ds.guests, ds.organisations)
    checked = check_guest_list(ds, ds.event(DEMO_LEISURE_EVENT_ID), imported, datetime.date(2026, 12, 1))
    by_name = {c.row.guest.name: c for c in checked}
    assert len(checked) == 12
    assert (by_name["Peter Lang"].result.light, by_name["Peter Lang"].result.forced_reason) == (
        Light.RED, PUBLIC_OFFICE_REASON)
    assert round(by_name["Jonas Albers"].bank_warning.total_eur, 2) == 192.86
    assert by_name["Jonas Albers"].result.light == Light.GREEN
    assert by_name["Carla Weber"].gift_warning.total_eur == 55.0
    assert sum(c.result.light == Light.GREEN for c in checked) == 11
    assert review_triggers(ds.event(DEMO_LEISURE_EVENT_ID), ds.settings) == [
        "Leisure event", "Hospitality €75.00 per person is above the €60.00 cap"]


@pytest.mark.parametrize("which", ["full", "small"])
def test_hamburg_and_hannover_lists_share_no_guest(which, request):
    ds, files = request.getfixturevalue(which), request.getfixturevalue(f"{which}_files")
    hamburg = read_guest_list(files["guest_list_hamburg"], ds.guests, ds.organisations)
    hannover = read_guest_list(files["guest_list"], ds.guests, ds.organisations)
    assert not {m.guest.id for m in hamburg.matched} & {m.guest.id for m in hannover.matched}
    assert hamburg.unmatched == [] and hamburg.duplicate_rows == []


@pytest.mark.parametrize("which", ["full", "small"])
def test_hamburg_event_personas_and_prior_reception(which, request):
    ds = request.getfixturevalue(which)
    e = ds.event(DEMO_LEISURE_EVENT_ID)
    assert (e.title, e.date, e.city, e.macro_region, e.host_organisation_id, e.topic, e.format) == (
        "Wine Evening Hamburg", datetime.date(2026, 12, 17), "Hamburg", "North", "bank-000", "markets",
        EventFormat.REGIONAL)
    assert (e.planned_invites, e.fixed_costs_eur, e.fixed_side_program_eur, e.per_head_variable_eur,
            e.gift_value_eur, e.purpose, e.created_by, e.status) == (
        30, 900.0, 600.0, 75.0, 25.0, EventPurpose.LEISURE, "Anna Organiser", EventStatus.PLANNED)
    by_name = {g.name: g for g in ds.guests}
    jonas, carla, peter = by_name["Jonas Albers"], by_name["Carla Weber"], by_name["Peter Lang"]
    assert (jonas.tier, jonas.is_securities_advisor, jonas.email) == (
        Tier.TEAM_LEAD, True, "jonas.albers@bank-000.example")
    assert (carla.tier, carla.email) == (Tier.BOARD, "carla.weber@bank-000.example")
    assert (peter.tier, peter.holds_public_office, peter.email) == (
        Tier.EMPLOYEE, True, "peter.lang@bank-000.example")
    assert all(g.organisation_id == "bank-000" for g in (jonas, carla, peter))
    r = ds.event(DEMO_PRIOR_RECEPTION_ID)
    assert (r.title, r.date, r.status, r.host_organisation_id, r.planned_invites, r.fixed_costs_eur,
            r.per_head_variable_eur, r.gift_value_eur) == (
        "Autumn Reception Hamburg", datetime.date(2026, 10, 8), EventStatus.SETTLED, "bank-000", 2, 60.0, 20.0, 30.0)
    invs = {i.guest_id: i for i in ds.invitations_for_event(DEMO_PRIOR_RECEPTION_ID)}
    assert set(invs) == {jonas.id, carla.id}
    assert (invs[jonas.id].status, invs[jonas.id].receives_gift) == (St.ATTENDED, False)
    assert (invs[carla.id].status, invs[carla.id].receives_gift) == (St.ATTENDED, True)
    assert ds.settings.bank_limits == (BankLimit("bank-000", Tier.TEAM_LEAD, 150.0),)
    assert not [i for i in ds.invitations if i.guest_id == peter.id]
    assert r.purpose == EventPurpose.MIXED  # it shows in the bank report at demo step 5.2
    assert ds.invitations_for_event(DEMO_LEISURE_EVENT_ID) == []


def test_a_fresh_dataset_has_exactly_one_pending_review(full, small):
    for ds in (full, small):
        pending = [e.id for e, _, status in reviewable_events(ds) if status == "pending"]
        assert pending == [DEMO_LEISURE_EVENT_ID]
    reviews = full.event_reviews
    assert reviews and all((r.reviewer, r.reviewer_role, r.decision, r.reason) == (
        "Cora Compliance", Role.COMPLIANCE, Decision.APPROVED, "Reviewed in the regular Compliance meeting.")
        for r in reviews)
    assert all(r.id == f"rev-{r.event_id}-generated" and r.decided_at.date() == TODAY for r in reviews)
    events = {e.id: e for e in full.events}
    assert all(events[r.event_id].status == EventStatus.PLANNED and review_triggers(events[r.event_id], full.settings)
               for r in reviews)


def test_history_registrations_are_confirmed_except_every_tenth(full):
    history = [i for i in full.invitations if i.event_id.startswith("ev-")]
    by_event = collections.defaultdict(list)
    for i in history:
        if i.status in (St.REGISTERED, St.ATTENDED, St.NO_SHOW):
            by_event[i.event_id].append(i)
    assert by_event
    for invs in by_event.values():
        ordered = sorted(invs, key=lambda i: i.guest_id)
        assert [i.policy_confirmed for i in ordered] == [None if n % 10 == 9 else True for n in range(len(ordered))]
    assert all(i.policy_confirmed is None for i in history if i.status in (St.INVITED, St.DECLINED))


def test_cli_refuses_an_outdated_database_without_fresh(tmp_path):
    import sqlite3
    db = tmp_path / "old.sqlite"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE approval_requests (id TEXT)")
    conn.close()
    demo = tmp_path / "demo"
    with pytest.raises(SystemExit) as err:
        main(["--db", str(db), "--demo-dir", str(demo), "--scale", "0.1"])
    assert "--fresh" in str(err.value) and "older version" in str(err.value)
    assert not demo.exists()
    main(["--db", str(db), "--demo-dir", str(demo), "--scale", "0.1", "--fresh"])
    assert load_dataset(connect(db)).events


def test_cli_writes_db_and_demo_files(tmp_path):
    db = tmp_path / "data" / "demo.sqlite"
    main(["--db", str(db), "--demo-dir", str(tmp_path / "demo"), "--seed", "42", "--scale", "0.1"])
    assert load_dataset(connect(db)) == generate(42, scale=0.1)
    for name in ("guest_list_hannover.xlsx", "checkin_hannover.xlsx", "invoice_hannover.xlsx",
                 "guest_list_hamburg.xlsx"):
        assert (tmp_path / "demo" / name).stat().st_size > 0


def test_cli_rerun_keeps_approval_records(tmp_path):
    db = tmp_path / "demo.sqlite"
    args = ["--db", str(db), "--demo-dir", str(tmp_path / "demo"), "--scale", "0.1"]
    main(args)
    req = ApprovalRequest("req-x", "inv-x", Light.ORANGE, "Speaker", "Anna Organiser", (Role.TEAM_LEAD,),
                          datetime.datetime(2026, 11, 30, 10, 0))
    conn = connect(db)
    append_request(conn, req)
    conn.close()
    main(args)
    assert load_dataset(connect(db)).requests == [req]



def test_all_guests_work_at_a_bank(full):
    assert all(full.org(g.organisation_id).type == OrgType.BANK for g in full.guests)
    assert sum(o.type == OrgType.PARTNER for o in full.organisations) == 0
    assert [o.city for o in full.organisations if o.type == OrgType.HOST_COMPANY] == ["Frankfurt"]


def test_advisor_flags(full):
    def share(tier):
        group = [g for g in full.guests if g.tier == tier]
        return sum(g.is_securities_advisor for g in group) / len(group)
    assert 0.5 <= share(Tier.EMPLOYEE) <= 0.7 and 0.3 <= share(Tier.TEAM_LEAD) <= 0.5
    assert share(Tier.MANAGER) == share(Tier.BOARD) == 0.0


def test_small_dataset_has_advisors_and_only_one_public_office_holder(small):
    assert any(g.is_securities_advisor for g in small.guests)
    assert [g.name for g in small.guests if g.holds_public_office] == ["Peter Lang"]


def test_cli_fresh_starts_from_a_clean_database(tmp_path, capsys):
    db = tmp_path / "demo.sqlite"
    args = ["--db", str(db), "--demo-dir", str(tmp_path / "demo"), "--scale", "0.1"]
    main(args)
    req = ApprovalRequest("req-x", "inv-x", Light.ORANGE, "Speaker", "Anna Organiser", (Role.TEAM_LEAD,),
                          datetime.datetime(2026, 11, 30, 10, 0))
    conn = connect(db)
    append_request(conn, req)
    conn.close()
    capsys.readouterr()
    main([*args, "--fresh"])
    assert load_dataset(connect(db)).requests == []
    assert f"Started a fresh database at {db}." in capsys.readouterr().out


def test_cli_reports_kept_requests_decisions_and_event_reviews(tmp_path, capsys):
    db = tmp_path / "demo.sqlite"
    args = ["--db", str(db), "--demo-dir", str(tmp_path / "demo"), "--scale", "0.1"]
    main(args)
    when = datetime.datetime(2026, 11, 30, 10, 0)
    conn = connect(db)
    for n in (1, 2):
        append_request(conn, ApprovalRequest(f"req-{n}", f"inv-{n}", Light.ORANGE, "Speaker", "Anna Organiser",
                                             (Role.TEAM_LEAD,), when))
    for approver, role in (("Tom Lead", Role.TEAM_LEAD), ("Cora Compliance", Role.COMPLIANCE)):
        append_decision(conn, ApprovalDecision("req-1", approver, role, Decision.APPROVED, when))
    append_decision(conn, ApprovalDecision("req-2", "Tom Lead", Role.TEAM_LEAD, Decision.APPROVED, when))
    append_event_review(conn, EventReview("rev-1", DEMO_LEISURE_EVENT_ID, "Cora Compliance", Role.COMPLIANCE,
                                          Decision.APPROVED, "Fine", when))
    conn.close()
    capsys.readouterr()
    main(args)
    out = capsys.readouterr().out
    assert ("Kept 2 approval request(s), 3 decision(s) and 1 event review(s) from the existing database. "
            "Use --fresh to start clean.") in out


def test_cli_prints_no_kept_message_for_a_clean_or_regenerated_database(tmp_path, capsys):
    args = ["--db", str(tmp_path / "demo.sqlite"), "--demo-dir", str(tmp_path / "demo"), "--scale", "0.1"]
    main([*args, "--fresh"])  # the generated history reviews are not "kept" records
    main(args)
    assert "Kept" not in capsys.readouterr().out


def test_cli_fresh_works_when_there_is_no_file_yet(tmp_path):
    db = tmp_path / "new" / "demo.sqlite"
    main(["--db", str(db), "--demo-dir", str(tmp_path / "demo"), "--scale", "0.1", "--fresh"])
    assert db.exists()


def test_settled_events_are_stamped_with_the_split_settings(full):
    # decision D17: history keeps its numbers when the settings change
    settled = [e for e in full.events if e.status == EventStatus.SETTLED]
    assert settled and all((e.settled_allocation_method, e.settled_count_individual_costs) == (
        full.settings.allocation_method, full.settings.count_individual_costs) for e in settled)


def test_personas_are_found_by_email_when_faker_makes_the_same_name(tmp_path):
    # seed 39: Faker creates its own "Jonas Albers" at another bank
    ds = generate(39)
    assert len([g for g in ds.guests if g.name == "Jonas Albers"]) == 2
    persona = next(g for g in ds.guests if g.email == "jonas.albers@bank-000.example")
    assert {i.guest_id for i in ds.invitations_for_event(DEMO_PRIOR_RECEPTION_ID)} >= {persona.id}
    files = write_demo_files(ds, tmp_path)
    imported = read_guest_list(files["guest_list_hamburg"], ds.guests, ds.organisations)
    assert len(imported.matched) == 12
    assert {m.guest.organisation_id for m in imported.matched} == {"bank-000"}
    assert persona.id in {m.guest.id for m in imported.matched}
    checked = check_guest_list(ds, ds.event(DEMO_LEISURE_EVENT_ID), imported, datetime.date(2026, 12, 1))
    jonas = next(c for c in checked if c.row.guest.id == persona.id)
    assert round(jonas.bank_warning.total_eur, 2) == 192.86
    assert [c.row.guest.name for c in checked if c.result.light == Light.RED] == ["Peter Lang"]
