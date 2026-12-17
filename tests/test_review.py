import dataclasses
import datetime
import re

import pytest

from eventcomp.approvals import ApprovalError, FourEyesViolation
from eventcomp.costs import expected_attendance_rate
from eventcomp.models import Decision, Event, EventFormat, EventPurpose, EventReview, Role
from eventcomp.review import (planned_hospitality_per_person, review_event, review_status, review_triggers,
                              reviewable_events, invitations_allowed)
from eventcomp.settings import default_settings

S = default_settings()
NOW = datetime.datetime(2026, 12, 1, 9, 30)
LATER = NOW + datetime.timedelta(hours=1)


def event(purpose=EventPurpose.TRAINING, planned_invites=30, fixed=900.0, side_fixed=600.0, per_head=75.0,
          hospitality_fixed=0.0, created_by="Anna Organiser") -> Event:
    """Per-head cost is all hospitality; the fixed costs are venue (the rest) and side program."""
    return Event("e1", "Forum", datetime.date(2026, 12, 10), "Hannover", "North", "host", "digital",
                 EventFormat.REGIONAL, planned_invites, fixed, per_head, 25.0, purpose=purpose,
                 created_by=created_by, fixed_hospitality_eur=hospitality_fixed, fixed_side_program_eur=side_fixed)


def review(decision, at, event_id="e1", reviewer="Cora Compliance") -> EventReview:
    return EventReview(f"rev-{event_id}-{at:%H%M}", event_id, reviewer, Role.COMPLIANCE, decision, "ok", at)


def test_leisure_and_hospitality_trigger_a_review():
    e = event(purpose=EventPurpose.LEISURE, planned_invites=30, fixed=900.0, side_fixed=600.0, per_head=75.0)
    assert planned_hospitality_per_person(e, S) == 75.0
    assert review_triggers(e, S) == ["Leisure event", "Hospitality €75.00 per person is above the €60.00 cap"]


def test_each_trigger_alone():
    assert review_triggers(event(purpose=EventPurpose.LEISURE, per_head=10.0), S) == ["Leisure event"]
    assert review_triggers(event(per_head=75.0), S) == ["Hospitality €75.00 per person is above the €60.00 cap"]


def test_fixed_hospitality_is_shared_among_the_expected_guests():
    e = event(fixed=1500.0, per_head=50.0, hospitality_fixed=600.0)
    share = 600.0 / (30 * expected_attendance_rate(e, S)) + 50.0
    assert planned_hospitality_per_person(e, S) == pytest.approx(share)
    assert review_triggers(e, S) == [f"Hospitality €{share:.2f} per person is above the €60.00 cap"]


@pytest.mark.parametrize("purpose", [EventPurpose.TRAINING, EventPurpose.PRODUCT_INFORMATION, EventPurpose.MIXED])
def test_hospitality_exactly_at_the_cap_needs_no_review(purpose):
    e = event(purpose=purpose, per_head=60.0)
    assert planned_hospitality_per_person(e, S) == 60.0
    assert review_triggers(e, S) == []
    assert review_status(e, [], S) == "not_needed"


def test_the_cap_comes_from_the_settings():
    s = dataclasses.replace(S, hospitality_cap_per_person_eur=80.0)
    assert review_triggers(event(per_head=75.0), s) == []
    assert review_triggers(event(per_head=85.0), s) == ["Hospitality €85.00 per person is above the €80.00 cap"]


def test_review_rules():
    e = event(purpose=EventPurpose.LEISURE)
    with pytest.raises(ApprovalError) as err:
        review_event(e, "Tom Teamlead", Role.TEAM_LEAD, Decision.APPROVED, "ok", NOW, S)
    assert str(err.value) == "Only Compliance reviews events."
    with pytest.raises(ApprovalError) as err:
        review_event(e, "  ", Role.COMPLIANCE, Decision.APPROVED, "ok", NOW, S)
    assert str(err.value) == "Your name is required to review an event."
    with pytest.raises(ApprovalError) as err:
        review_event(e, "Cora Compliance", Role.COMPLIANCE, Decision.APPROVED, "   ", NOW, S)
    assert str(err.value) == "A reason is required."
    with pytest.raises(FourEyesViolation) as err:
        review_event(e, "Anna Organiser", Role.COMPLIANCE, Decision.APPROVED, "ok", NOW, S)
    assert str(err.value) == "The person who created the event cannot review it."
    with pytest.raises(ApprovalError) as err:
        review_event(event(per_head=10.0), "Cora Compliance", Role.COMPLIANCE, Decision.APPROVED, "ok", NOW, S)
    assert str(err.value) == "This event needs no review."


def test_creator_cannot_review_their_own_event():
    with pytest.raises(FourEyesViolation):
        review_event(event(purpose=EventPurpose.LEISURE), " anna organiser", Role.COMPLIANCE, Decision.APPROVED,
                     "ok", NOW, S)


def test_an_event_without_a_recorded_creator_can_be_reviewed_by_anyone_in_compliance():
    e = event(purpose=EventPurpose.LEISURE, created_by="")
    r = review_event(e, "Cora Compliance", Role.COMPLIANCE, Decision.REJECTED, " Too lavish ", NOW, S)
    assert (r.event_id, r.reviewer, r.reviewer_role, r.decision, r.reason, r.decided_at) == (
        "e1", "Cora Compliance", Role.COMPLIANCE, Decision.REJECTED, "Too lavish", NOW)
    assert re.fullmatch(r"rev-e1-[0-9a-f]{8}", r.id)


def test_two_reviews_get_different_ids():
    e = event(purpose=EventPurpose.LEISURE)
    a = review_event(e, "Cora Compliance", Role.COMPLIANCE, Decision.APPROVED, "ok", NOW, S)
    b = review_event(e, "Cora Compliance", Role.COMPLIANCE, Decision.APPROVED, "ok", NOW, S)
    assert a.id != b.id


def test_latest_review_decides():
    e = event(purpose=EventPurpose.LEISURE)
    approved, rejected = review(Decision.APPROVED, NOW), review(Decision.REJECTED, LATER)
    assert review_status(e, [], S) == "pending"
    assert review_status(e, [approved], S) == "approved"
    assert review_status(e, [approved, rejected], S) == "rejected"
    assert review_status(e, [rejected, approved], S) == "rejected"  # by time, not by list order
    assert review_status(e, [review(Decision.APPROVED, NOW, event_id="other")], S) == "pending"


@pytest.mark.parametrize("status, allowed", [("not_needed", True), ("approved", True), ("pending", False),
                                             ("rejected", False)])
def test_invitations_are_allowed_unless_the_review_is_pending_or_rejected(status, allowed):
    assert invitations_allowed(status) is allowed


def test_reviews_do_not_matter_for_an_event_that_needs_none():
    assert review_status(event(per_head=10.0), [review(Decision.REJECTED, NOW)], S) == "not_needed"


def test_reviewable_events_lists_planned_events_that_need_a_review():
    from eventcomp.models import Dataset, EventStatus
    leisure = event(purpose=EventPurpose.LEISURE)
    fine = dataclasses.replace(event(per_head=10.0), id="e2")
    held = dataclasses.replace(event(purpose=EventPurpose.LEISURE), id="e3", status=EventStatus.HELD)
    ds = Dataset([], [], [fine, held, leisure], [], [], [], S, [review(Decision.APPROVED, NOW)])
    assert reviewable_events(ds) == [(leisure, ["Leisure event", "Hospitality €75.00 per person is above the €60.00 cap"],
                                      "approved")]
