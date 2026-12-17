import dataclasses
import datetime
import json
import sqlite3

import pytest

from eventcomp.models import (ApprovalDecision, ApprovalRequest, CostCategory, Dataset, Decision, Event,
                              EventFormat, EventPurpose, EventReview, EventStatus, Guest, Invitation, InvitationSource, InvitationStatus as St,
                              Light, Organisation, OrgType, Role, Tier, TierPolicy)
from eventcomp.settings import BankLimit, default_settings
from eventcomp import store
from eventcomp.store import (SchemaOutdatedError, append_decision, append_event_review, append_request, connect, load_dataset, read_dataset,
                             save_dataset, save_settings, upsert_event, upsert_invitations)

T0 = datetime.datetime(2026, 11, 30, 9, 15, 30)


def sample() -> Dataset:
    orgs = [Organisation("o1", "Regionalbank Elbe-Nord eG", OrgType.BANK, "Hamburg", "Hamburg", "North"),
            Organisation("ui", "Muster Invest", OrgType.HOST_COMPANY, "Frankfurt", "Hesse", "Central")]
    guests = [Guest("g1", "Max Muster", "max@bank.de", "o1", Tier.EMPLOYEE, "North", ("digital", "esg")),
              Guest("g2", "Erika Beispiel", "erika@bank.de", "o1", Tier.BOARD, "North", (), 950.5)]
    events = [Event("e1", "Forum", datetime.date(2026, 12, 10), "Hannover", "North", "o1", "digital",
                    EventFormat.REGIONAL, 100, 6000.0, 40.0, 25.0),
              Event("e2", "Roundtable", datetime.date(2026, 3, 4), "Berlin", "East", "ui", "esg",
                    EventFormat.NATIONAL, 6, 1200.0, 60.0, 0.0, EventStatus.SETTLED, 0.85, 1100.0, 55.5)]
    invs = [Invitation("i1", "e1", "g1", St.INVITED),
            Invitation("i2", "e2", "g1", St.ATTENDED, receives_gift=False, planned_individual_eur=300.0,
                       actual_individual_eur=280.25, source=InvitationSource.SUGGESTION, strategic=True,
                       strategic_reason="Key contact", light_at_invite=Light.YELLOW, created_at=T0,
                       was_registered=True),
            Invitation("i3", "e2", "g2", St.NO_SHOW, source=InvitationSource.IMPORT)]
    reqs = [ApprovalRequest("req-i2-abc", "i2", Light.ORANGE, "Speaker", "Anna Organiser", (Role.TEAM_LEAD,), T0)]
    decs = [ApprovalDecision("req-i2-abc", "Tom Teamlead", Role.TEAM_LEAD, Decision.APPROVED,
                             T0 + datetime.timedelta(hours=2))]
    s = dataclasses.replace(default_settings(), yellow_from=0.75, allocation_method="registered",
                            hard_block=True, count_individual_costs=False)
    return Dataset(orgs, guests, events, invs, reqs, decs, s)


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "sub" / "test.sqlite")
    yield c
    c.close()


def test_round_trip_dataset_is_equal(conn):
    ds = sample()
    save_dataset(conn, ds)
    assert load_dataset(conn) == ds


def test_round_trip_survives_reopening_the_file(tmp_path):
    path = tmp_path / "db.sqlite"
    c = connect(path)
    save_dataset(c, sample())
    c.close()
    assert load_dataset(connect(path)) == sample()


def test_save_dataset_replaces_master_data(conn):
    ds = sample()
    save_dataset(conn, ds)
    smaller = dataclasses.replace(ds, guests=ds.guests[:1], invitations=ds.invitations[:1],
                                  requests=[], decisions=[])
    save_dataset(conn, smaller)
    loaded = load_dataset(conn)
    assert loaded.guests == ds.guests[:1] and loaded.invitations == ds.invitations[:1]
    assert loaded.requests == ds.requests and loaded.decisions == ds.decisions  # never deleted


def test_upsert_invitation_replaces_by_id(conn):
    save_dataset(conn, sample())
    changed = dataclasses.replace(sample().invitations[0], status=St.REGISTERED)
    new = Invitation("i9", "e1", "g2", St.INVITED)
    upsert_invitations(conn, [changed, new])
    loaded = load_dataset(conn).invitations
    assert len(loaded) == 4
    assert {i.id: i for i in loaded}["i1"] == changed and changed.was_registered is True
    assert {i.id: i for i in loaded}["i9"] == new


def test_second_invitation_for_same_event_and_guest_is_rejected(conn):
    save_dataset(conn, sample())
    with pytest.raises(sqlite3.IntegrityError):
        upsert_invitations(conn, [Invitation("other-id", "e1", "g1", St.INVITED)])
    assert [i.id for i in load_dataset(conn).invitations] == ["i1", "i2", "i3"]  # nothing deleted


def test_was_registered_round_trips(conn):
    save_dataset(conn, sample())
    declined = Invitation("i1", "e1", "g1", St.DECLINED, was_registered=True)
    upsert_invitations(conn, [declined])
    assert {i.id: i for i in load_dataset(conn).invitations}["i1"].was_registered is True


def test_replacement_link_round_trips(conn):
    save_dataset(conn, sample())
    repl = Invitation("i9", "e1", "g2", St.INVITED, source=InvitationSource.SUGGESTION, replaces_guest_id="g1")
    upsert_invitations(conn, [repl])
    assert {i.id: i for i in load_dataset(conn).invitations}["i9"].replaces_guest_id == "g1"


def test_upsert_event_inserts_and_updates(conn):
    save_dataset(conn, sample())
    held = dataclasses.replace(sample().events[0], status=EventStatus.HELD)
    upsert_event(conn, held)
    new = dataclasses.replace(held, id="e3", title="New")
    upsert_event(conn, new)
    assert load_dataset(conn).events == [held, sample().events[1], new]


def test_settings_round_trip(conn):
    save_dataset(conn, sample())
    s = dataclasses.replace(default_settings(), attendance_rate_small=0.8, small_event_threshold=12)
    policies = dict(s.tier_policies)
    policies[Tier.MANAGER] = TierPolicy(Tier.MANAGER, 650.0, 0.05)
    s = dataclasses.replace(s, tier_policies=policies)
    save_settings(conn, s)
    assert load_dataset(conn).settings == s


def test_empty_database_loads_default_settings(conn):
    ds = load_dataset(conn)
    assert (ds.events, ds.invitations, ds.requests) == ([], [], [])
    assert ds.settings == default_settings()


def test_approval_records_are_appended(conn):
    save_dataset(conn, sample())
    r = ApprovalRequest("req-i1-def", "i1", Light.RED, "Board member", "Anna Organiser", (Role.COMPLIANCE,), T0)
    d = ApprovalDecision("req-i1-def", "Clara Compliance", Role.COMPLIANCE, Decision.REJECTED, T0)
    append_request(conn, r)
    append_decision(conn, d)
    loaded = load_dataset(conn)
    assert loaded.requests[-1] == r and loaded.decisions[-1] == d


def test_approval_tables_are_append_only(conn):
    save_dataset(conn, sample())
    req, dec = sample().requests[0], sample().decisions[0]
    with pytest.raises(sqlite3.IntegrityError):
        append_request(conn, req)
    with pytest.raises(sqlite3.IntegrityError):
        append_decision(conn, dataclasses.replace(dec, decision=Decision.REJECTED))
    for sql in ("UPDATE approval_requests SET reason = 'x'", "DELETE FROM approval_requests",
                "UPDATE approval_decisions SET decision = 'rejected'", "DELETE FROM approval_decisions"):
        with pytest.raises(sqlite3.IntegrityError):
            with conn:
                conn.execute(sql)
    assert load_dataset(conn).requests == [req] and load_dataset(conn).decisions == [dec]


def test_saving_the_same_dataset_twice_keeps_one_copy_of_each_approval_record(conn):
    save_dataset(conn, sample())
    save_dataset(conn, sample())
    assert load_dataset(conn) == sample()



def test_read_dataset_closes_its_connection(tmp_path, monkeypatch):
    # review minor 12: the dashboard opened a connection per cache miss and never closed it
    path = tmp_path / "db.sqlite"
    c = connect(path)
    save_dataset(c, sample())
    c.close()
    opened = []
    real_connect = store.connect
    monkeypatch.setattr(store, "connect", lambda p: opened.append(real_connect(p)) or opened[-1])
    assert read_dataset(path) == sample()
    with pytest.raises(sqlite3.ProgrammingError):
        opened[0].execute("SELECT 1")



def test_requests_round_trip_event_and_guest(conn):
    save_dataset(conn, sample())
    req = ApprovalRequest("req-x", "i1", Light.RED, "Board", "Anna", (Role.COMPLIANCE,), T0, "e1", "g1")
    append_request(conn, req)
    assert {r.id: r for r in load_dataset(conn).requests}["req-x"] == req


REVIEW = EventReview("rev-e1-1", "e1", "Tom Teamlead", Role.TEAM_LEAD, Decision.APPROVED, "Agenda is professional", T0)


def test_new_fields_round_trip(conn):
    ds = sample()
    guest = dataclasses.replace(ds.guests[0], is_securities_advisor=True, holds_public_office=True)
    event = dataclasses.replace(
        ds.events[0], purpose=EventPurpose.MIXED, created_by="Anna Organiser", fixed_hospitality_eur=500.0,
        fixed_side_program_eur=300.0, per_head_side_program_eur=12.5, actual_fixed_hospitality_eur=450.0,
        actual_fixed_side_program_eur=310.0, actual_per_head_side_program_eur=11.0)
    inv = dataclasses.replace(ds.invitations[0], policy_confirmed=True)
    req = ApprovalRequest("req-multi", "i1", Light.RED, "Public office", "Anna", (Role.TEAM_LEAD, Role.COMPLIANCE), T0)
    new = dataclasses.replace(ds, guests=[guest, *ds.guests[1:]], events=[event, *ds.events[1:]],
                              invitations=[inv, *ds.invitations[1:]], requests=[*ds.requests, req],
                              event_reviews=[REVIEW])
    save_dataset(conn, new)
    loaded = load_dataset(conn)
    assert loaded == new
    assert all(type(x) is Role for r in loaded.requests for x in r.required_roles)  # read back as Role, not str


def test_required_roles_are_coerced_to_roles():
    r = ApprovalRequest("r", "i1", Light.ORANGE, "x", "Anna", ("team_lead", "compliance"), T0)
    assert r.required_roles == (Role.TEAM_LEAD, Role.COMPLIANCE)
    assert all(type(x) is Role for x in r.required_roles)  # == alone passes for plain strings (StrEnum)


def test_event_reviews_are_append_only(conn):
    append_event_review(conn, REVIEW)
    assert load_dataset(conn).event_reviews == [REVIEW]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE event_reviews SET reason = 'x'")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM event_reviews")


def test_saving_the_same_dataset_twice_keeps_one_copy_of_each_event_review(conn):
    ds = dataclasses.replace(sample(), event_reviews=[REVIEW])
    save_dataset(conn, ds)
    save_dataset(conn, ds)
    assert load_dataset(conn).event_reviews == [REVIEW]


def test_a_request_takes_one_decision_per_role(conn):
    append_decision(conn, ApprovalDecision("req-1", "Tom", Role.TEAM_LEAD, Decision.APPROVED, T0))
    append_decision(conn, ApprovalDecision("req-1", "Cora", Role.COMPLIANCE, Decision.APPROVED, T0))
    with pytest.raises(sqlite3.IntegrityError):
        append_decision(conn, ApprovalDecision("req-1", "Tina", Role.TEAM_LEAD, Decision.REJECTED, T0))


def test_settings_with_bank_limits_and_categories_round_trip(conn):
    s = dataclasses.replace(default_settings(), counted_categories=(CostCategory.HOSPITALITY, CostCategory.SIDE_PROGRAM),
                            bank_limits=(BankLimit("bank-1", Tier.TEAM_LEAD, 150.0), BankLimit("bank-2", None, 400.0)),
                            gift_tax_threshold_eur=40.0, apply_37b=False)
    save_settings(conn, s)
    assert load_dataset(conn).settings == s


def test_settings_json_without_the_new_keys_loads_defaults(conn):
    conn.execute("INSERT INTO settings (id, data) VALUES (1, ?)",
                 (json.dumps({"yellow_from": 0.7, "tier_policies": []}),))
    s = load_dataset(conn).settings
    assert (s.yellow_from, s.counted_categories, s.bank_limits) == (0.7, default_settings().counted_categories, ())


def test_new_database_is_stamped_version_2(conn):
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 2


def test_reopening_a_version_2_database_is_fine(tmp_path):
    path = tmp_path / "db.sqlite"
    connect(path).close()
    connect(path).close()


def test_old_database_is_refused_with_a_clear_message(tmp_path):
    path = tmp_path / "old.sqlite"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE approval_requests (id TEXT PRIMARY KEY, invitation_id TEXT, light TEXT, reason TEXT, "
                "requested_by TEXT, required_role TEXT, created_at TEXT)")
    old.close()
    with pytest.raises(SchemaOutdatedError, match="--fresh") as err:
        connect(path)
    assert str(path) in str(err.value)
