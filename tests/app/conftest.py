"""Shared fixtures for the page tests: a small generated dataset with the demo files."""
import datetime

import pytest

from eventcomp.excel_io import read_checkin, read_guest_list
from eventcomp.generator import DEMO_EVENT_ID, generate, write_demo_files
from eventcomp.postevent import apply_checkin
from eventcomp.store import connect, load_dataset, save_dataset, upsert_event, upsert_invitations
from eventcomp.workflow import check_guest_list, plan_invitations, simulate_registrations


@pytest.fixture(scope="session")
def small(tmp_path_factory):
    ds = generate(42, scale=0.1)
    files = write_demo_files(ds, tmp_path_factory.mktemp("demo"))
    return ds, files


@pytest.fixture
def demo_db(small, tmp_path, monkeypatch):
    """A fresh database per test, with EVENTCOMP_DB pointing at it."""
    ds, files = small
    path = tmp_path / "demo.sqlite"
    conn = connect(path)
    save_dataset(conn, ds)
    conn.close()
    monkeypatch.setenv("EVENTCOMP_DB", str(path))
    return path, ds, files


@pytest.fixture
def demo_db_with_registrations(demo_db):
    """The demo list imported (97 clean guests invited) and every invited guest registered."""
    path, ds, files = demo_db
    event = ds.event(DEMO_EVENT_ID)
    imported = read_guest_list(files["guest_list"], ds.guests, ds.organisations)
    checked = check_guest_list(ds, event, imported, datetime.date(2026, 12, 1))
    plan = plan_invitations(ds, event, checked, {}, datetime.datetime(2026, 12, 1, 9, 0))
    conn = connect(path)
    upsert_invitations(conn, simulate_registrations(plan.created))
    conn.close()
    return path, ds, files


@pytest.fixture
def demo_db_held(demo_db_with_registrations):
    """The demo event held: the demo check-in list (20 of 97 registered guests) applied."""
    path, ds, files = demo_db_with_registrations
    conn = connect(path)
    current = load_dataset(conn)
    attended, _ = read_checkin(files["checkin"], current.guests)
    result = apply_checkin(current.event(DEMO_EVENT_ID), current.invitations_for_event(DEMO_EVENT_ID), attended)
    upsert_event(conn, result.event)
    upsert_invitations(conn, result.invitations)
    conn.close()
    return path, ds, files
