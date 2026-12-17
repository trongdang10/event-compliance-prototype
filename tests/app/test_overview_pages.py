"""Dashboard, Settings and Assumptions & Decisions pages (Task 14), driven with Streamlit's AppTest."""
import dataclasses
import datetime
from pathlib import Path

from streamlit.testing.v1 import AppTest

from eventcomp import workflow
from eventcomp.approvals import request_approval
from eventcomp.generator import DEMO_EVENT_ID, DEMO_LEISURE_EVENT_ID
from eventcomp.models import CostCategory, EventPurpose, EventStatus, Light, OrgType, Tier
from eventcomp.settings import PRESET_LABELS, BankLimit, matching_preset
from eventcomp.store import append_request, connect, load_dataset, upsert_event

ROOT = Path(__file__).resolve().parents[2]
DASHBOARD = str(ROOT / "app/Dashboard.py")
APPROVALS = str(ROOT / "app/pages/3_Approvals.py")
SETTINGS = str(ROOT / "app/pages/7_Settings.py")
ASSUMPTIONS = str(ROOT / "app/pages/8_Assumptions_and_Decisions.py")
HOW_IT_WORKS = str(ROOT / "app/pages/10_How_it_works.py")
POST = str(ROOT / "app/pages/4_Post_Event.py")
TIMEOUT = 60


def db(path):
    return load_dataset(connect(path))


def metrics(at) -> dict[str, str]:
    return {m.label: m.value for m in at.metric}


def table_with(at, column):
    frames = [d.value for d in at.dataframe if column in d.value.columns]
    return frames[0] if frames else None


def test_dashboard_shows_tiles_and_fairness_table(demo_db):
    at = AppTest.from_file(DASHBOARD, default_timeout=TIMEOUT)
    at.run()
    assert not at.exception, at.exception
    assert {"🟡 Yellow guests", "🟠 Orange guests", "🔴 Red guests", "Retroactive breaches", "Pending approvals",
            "Strategic picks"} <= set(metrics(at))
    # one row per tier and approach, so the table stays narrow enough to show every column
    table = table_with(at, "Gini")
    assert list(table.columns) == ["Tier", "Approach", "CV", "Gini", "Top 10% share", "Guests over limit"]
    assert list(zip(table["Tier"], table["Approach"]))[:2] == [("Employee / Advisor", "Status quo"), ("Employee / Advisor", "System")]
    assert len(table) == 8
    assert at.get("arrow_vega_lite_chart") or at.get("vega_lite_chart")  # the distribution chart


def test_dashboard_counts_the_demo_retroactive_breaches(demo_db_held):
    # the 20 demo attendees were green when invited and are red now: the same 20 as on Post-Event
    at = AppTest.from_file(DASHBOARD, default_timeout=TIMEOUT)
    at.run()
    assert not at.exception, at.exception
    assert metrics(at)["Retroactive breaches"] == "20"


def test_dashboard_shows_the_new_tiles(demo_db_held):
    path, ds, _ = demo_db_held
    conn = connect(path)
    upsert_event(conn, dataclasses.replace(db(path).event(DEMO_EVENT_ID), id="ev-golf", title="Golf Day",
                                           purpose=EventPurpose.LEISURE, created_by="Anna Organiser",
                                           status=EventStatus.PLANNED))
    conn.close()
    at = AppTest.from_file(DASHBOARD, default_timeout=TIMEOUT)
    at.run()
    assert not at.exception, at.exception
    current = db(path)
    summary = workflow.dashboard_summary(current, 2026)
    queue = workflow.compliance_queue(current, 2026)
    shown = metrics(at)
    assert shown["Event reviews pending"] == "2" == str(summary.event_reviews_pending)  # Golf Day and Wine Evening
    assert shown["Gift > €50 (tax)"] == str(summary.gift_threshold_crossings)
    assert shown["Compliance queue"] == str(summary.compliance_queue_items)
    assert summary.compliance_queue_items == (len(queue.red_requests) + len(queue.event_reviews)
                                              + len(queue.breaches) + len(queue.hospitality_over_cap))
    assert {e.id for e in queue.event_reviews} == {"ev-golf", DEMO_LEISURE_EVENT_ID}
    assert len([r for r in queue.breaches if r.breach.event_id == DEMO_EVENT_ID]) == 20
    captions = [c.value for c in at.caption]
    assert "Limits: Assumed Muster Invest policy (200 / 300 / 500 / 800 €)" in captions
    assert "Totals are Muster Invest's share only." in captions


def test_approvals_page_has_the_compliance_queue_tab(demo_db_held):
    path, ds, _ = demo_db_held
    queue = workflow.compliance_queue(db(path), 2026)
    at = AppTest.from_file(APPROVALS, default_timeout=TIMEOUT)
    at.run()
    assert not at.exception, at.exception
    assert [t.label for t in at.tabs] == ["Guest approvals", "Event reviews", "Compliance queue"]
    titles = [s.value for s in at.subheader]
    for heading in ("Open red requests (0)", "Events waiting for a review (1)",  # Wine Evening Hamburg
                    f"Retroactive breaches ({len(queue.breaches)})",
                    f"Hospitality above the cap ({len(queue.hospitality_over_cap)})"):
        assert heading in titles
    breaches = table_with(at, "Cause")
    assert list(breaches.columns) == ["Guest", "Event", "Light", "Used before €", "Used after €", "Cause"]
    assert len(breaches) == len(queue.breaches)
    assert ("Every guest whom a held event of this year pushed over the limit, including events whose lists were "
            "not checked by this tool. The Dashboard tile counts only invitations this tool checked.") in [
        c.value for c in at.caption]
    demo = breaches[breaches["Event"] == ds.event(DEMO_EVENT_ID).title]
    assert len(demo) == 20 and set(demo["Cause"]) == {"low attendance"}
    assert workflow.SHARE_CAPTION in [c.value for c in at.caption]
    at.selectbox(key="queue_year").set_value(2025).run()
    last_year = workflow.compliance_queue(db(path), 2025)
    assert f"Retroactive breaches ({len(last_year.breaches)})" in [s.value for s in at.subheader]


def test_the_queue_lists_open_red_requests_events_for_review_and_hospitality_over_the_cap(demo_db_held):
    path, ds, _ = demo_db_held
    event = db(path).event(DEMO_EVENT_ID)
    before = workflow.compliance_queue(db(path), 2026)
    guest = next(g for g in ds.guests if g.tier == Tier.EMPLOYEE)
    req = request_approval(f"inv-{event.id}-{guest.id}", Light.RED, "Board member of the host bank", "Anna Organiser",
                           datetime.datetime(2026, 12, 1, 9, 0), event_id="ev-golf", guest_id=guest.id)
    conn = connect(path)
    upsert_event(conn, dataclasses.replace(event, fixed_hospitality_eur=1000.0))  # 1000 / 20 + 40 = 90 per attendee
    upsert_event(conn, dataclasses.replace(event, id="ev-golf", title="Golf Day", purpose=EventPurpose.LEISURE,
                                           created_by="Anna Organiser", status=EventStatus.PLANNED))
    append_request(conn, req)
    conn.close()
    at = AppTest.from_file(APPROVALS, default_timeout=TIMEOUT)
    at.run()
    assert not at.exception, at.exception
    titles = [s.value for s in at.subheader]
    assert {"Open red requests (1)", "Events waiting for a review (2)",  # Wine Evening and Golf Day
            f"Hospitality above the cap ({len(before.hospitality_over_cap) + 1})"} <= set(titles)
    over = table_with(at, "Per attendee €")
    assert list(over.columns) == ["Event", "Date", "Per attendee €", "Cap €"]
    demo = over[over["Event"] == event.title]
    assert [(r["Per attendee €"], r["Cap €"]) for _, r in demo.iterrows()] == [(90.0, 60.0)]
    red = table_with(at, "Waiting for")
    assert list(red["Reason"]) == ["Board member of the host bank"]


def test_invalid_settings_not_saved(demo_db):
    path, ds, _ = demo_db
    at = AppTest.from_file(SETTINGS, default_timeout=TIMEOUT)
    at.run()
    at.number_input(key="yellow_from").set_value(120.0)  # percent of the limit: 1.2
    at.number_input(key="tolerance-employee").set_value(-5.0)
    at.button(key="save").click().run()
    assert not at.exception
    errors = " ".join(e.value for e in at.error)
    assert "Yellow threshold" in errors and "Employee / Advisor: tolerance" in errors
    assert db(path).settings == ds.settings


def test_valid_settings_are_saved(demo_db):
    path, _, _ = demo_db
    at = AppTest.from_file(SETTINGS, default_timeout=TIMEOUT)
    at.run()
    at.number_input(key="limit-board").set_value(900.0)
    at.number_input(key="yellow_from").set_value(75.0)
    at.toggle(key="hard_block").set_value(True)
    at.button(key="save").click().run()
    assert not at.exception and not at.error
    s = db(path).settings
    assert (s.tier_policies["board"].annual_limit_eur, s.yellow_from, s.hard_block) == (900.0, 0.75, True)


def test_switching_allocation_to_registered_changes_post_event_shares(demo_db_held):
    path, _, _ = demo_db_held
    at = AppTest.from_file(SETTINGS, default_timeout=TIMEOUT)
    at.run()
    at.radio(key="allocation_method").set_value("registered")
    at.button(key="save").click().run()
    assert not at.exception and db(path).settings.allocation_method == "registered"

    post = AppTest.from_file(POST, default_timeout=TIMEOUT)
    post.run()
    post.selectbox(key="event").set_value(DEMO_EVENT_ID).run()
    entries = table_with(post, "Basis")
    # held, no invoice yet: planned fixed costs split among the 97 registered guests, not the 20 attendees
    assert set(entries.loc[entries["Kind"] == "share", "Amount €"]) == {round(6000 / 97 + 40, 2)}
    assert table_with(post, "Cause") is None  # 101.86 + 25 stays green: no retroactive breaches


def test_assumptions_page_runs_without_the_docs(demo_db):
    at = AppTest.from_file(ASSUMPTIONS, default_timeout=TIMEOUT)
    at.run()
    assert not at.exception and at.title



def test_how_it_works_page_renders(demo_db):
    at = AppTest.from_file(HOW_IT_WORKS, default_timeout=TIMEOUT)
    at.run()
    assert not at.exception and at.title
    text = " ".join(m.value for m in at.markdown)
    for heading in ("What the prototype checks", "Two-sided compliance", "What the prototype cannot see",
                    "Not legal advice"):
        assert heading in text


def test_dashboard_has_a_year_selector_opening_on_the_latest_year_with_data(demo_db):
    # review 2026-12-01: a December breach must stay visible in January; a demo in 2027 must not open empty
    at = AppTest.from_file(DASHBOARD, default_timeout=TIMEOUT)
    at.run()
    year = at.selectbox(key="year")
    assert year.value == 2026
    assert "2025" in [str(o) for o in year.options]
    year.set_value(2025).run()
    assert not at.exception


# --- Settings: categories, thresholds, § 37b, bank limits, presets ----------------------------------
def test_invalid_hospitality_cap_not_saved(demo_db):
    path, ds, _ = demo_db
    at = AppTest.from_file(SETTINGS, default_timeout=TIMEOUT)
    at.run()
    at.number_input(key="hospitality_cap").set_value(0.0)
    at.button(key="save").click().run()
    assert not at.exception
    assert "Hospitality cap must be greater than 0." in [e.value for e in at.error]
    assert db(path).settings == ds.settings


def test_counted_categories_saved(demo_db):
    path, _, _ = demo_db
    at = AppTest.from_file(SETTINGS, default_timeout=TIMEOUT)
    at.run()
    assert at.multiselect(key="counted_categories").value == list(CostCategory)
    at.multiselect(key="counted_categories").set_value([CostCategory.HOSPITALITY, CostCategory.SIDE_PROGRAM])
    at.number_input(key="gift_threshold").set_value(40.0)
    at.number_input(key="hospitality_cap").set_value(55.0)
    at.number_input(key="flat_tax_rate").set_value(25.0)
    at.toggle(key="apply_37b").set_value(False)
    at.button(key="save").click().run()
    assert not at.exception and not at.error
    s = db(path).settings
    assert s.counted_categories == (CostCategory.HOSPITALITY, CostCategory.SIDE_PROGRAM)
    assert (s.gift_tax_threshold_eur, s.hospitality_cap_per_person_eur, s.flat_tax_rate, s.apply_37b) == (40.0, 55.0, 0.25, False)
    empty = AppTest.from_file(SETTINGS, default_timeout=TIMEOUT)
    empty.run()
    empty.multiselect(key="counted_categories").set_value([])
    empty.button(key="save").click().run()
    assert "Count at least one cost category toward the limit." in [e.value for e in empty.error]
    assert db(path).settings == s


def test_bank_limit_added_and_removed(demo_db):
    path, ds, _ = demo_db
    bank = next(o for o in ds.organisations if o.type == OrgType.BANK)
    at = AppTest.from_file(SETTINGS, default_timeout=TIMEOUT)
    at.run()
    assert at.selectbox(key="bank_limit_tier").options[0] == "All tiers"
    at.selectbox(key="bank_limit_org").set_value(bank.id)
    at.number_input(key="bank_limit_amount").set_value(150.0)
    at.button(key="add_bank_limit").click().run()
    assert not at.exception and not at.error
    demo_limit = BankLimit("bank-000", Tier.TEAM_LEAD, 150.0)  # the demo data already has one bank limit
    assert ds.settings.bank_limits == (demo_limit,) and bank.id == "bank-000"
    assert db(path).settings.bank_limits == (demo_limit, BankLimit(bank.id, None, 150.0))
    at.selectbox(key="bank_limit_org").set_value(bank.id)
    at.selectbox(key="bank_limit_tier").set_value(Tier.EMPLOYEE)
    at.number_input(key="bank_limit_amount").set_value(80.0)
    at.button(key="add_bank_limit").click().run()
    assert db(path).settings.bank_limits == (demo_limit, BankLimit(bank.id, None, 150.0),
                                             BankLimit(bank.id, Tier.EMPLOYEE, 80.0))
    at.selectbox(key="bank_limit_org").set_value(bank.id)
    at.selectbox(key="bank_limit_tier").set_value(None)
    at.number_input(key="bank_limit_amount").set_value(90.0)  # all tiers again: set twice
    at.button(key="add_bank_limit").click().run()
    assert f"Bank limit for {bank.id} (all tiers) is set twice." in [e.value for e in at.error]
    assert len(db(path).settings.bank_limits) == 3
    at.button(key="remove-bank-limit-1").click().run()  # the all-tiers limit, after the demo limit
    assert not at.exception
    assert db(path).settings.bank_limits == (demo_limit, BankLimit(bank.id, Tier.EMPLOYEE, 80.0))


def test_ris_preset_fills_the_limits_and_is_saved(demo_db):
    path, ds, _ = demo_db
    at = AppTest.from_file(SETTINGS, default_timeout=TIMEOUT)
    at.run()
    assert PRESET_LABELS["default"] in [c.value for c in at.caption]
    assert at.selectbox(key="preset").options == [PRESET_LABELS["default"], PRESET_LABELS["ris_what_if"]]
    at.selectbox(key="preset").set_value("ris_what_if")
    at.button(key="load_preset").click().run()
    assert not at.exception
    assert [at.number_input(key=f"limit-{t.value}").value for t in Tier] == [100.0] * 4
    assert db(path).settings == ds.settings  # nothing is stored until Save
    at.button(key="save").click().run()
    assert not at.exception and not at.error
    assert matching_preset(db(path).settings) == "ris_what_if"
    again = AppTest.from_file(SETTINGS, default_timeout=TIMEOUT)
    again.run()
    assert PRESET_LABELS["ris_what_if"] in [c.value for c in again.caption]
