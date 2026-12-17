import datetime
import re

import pytest

from eventcomp.approvals import (ApprovalError, FourEyesViolation, MIN_RED_JUSTIFICATION, decide,
                                 is_invitation_cleared, missing_roles, request_approval, required_roles_for,
                                 status_of)
from eventcomp.models import Decision, Light, Role

NOW = datetime.datetime(2026, 12, 1, 9, 30)
LATER = NOW + datetime.timedelta(hours=1)


def req(light=Light.ORANGE, by="Anna Organiser", invitation="inv1", now=NOW, reason="Key partner for the topic"):
    return request_approval(invitation, light, reason, by, now)


def both(r, first="Tom Teamlead", second="Cora Compliance"):
    """Team Lead and Compliance approve `r`: the two decisions."""
    d1 = decide(r, [], first, Role.TEAM_LEAD, Decision.APPROVED, LATER)
    return [d1, decide(r, [d1], second, Role.COMPLIANCE, Decision.APPROVED, LATER)]


def test_orange_and_red_need_team_lead_and_compliance():
    assert req(Light.ORANGE).required_roles == req(Light.RED, reason="Keynote speaker on digital banking").required_roles \
        == (Role.TEAM_LEAD, Role.COMPLIANCE)
    assert required_roles_for(Light.ORANGE) == required_roles_for(Light.RED) == (Role.TEAM_LEAD, Role.COMPLIANCE)
    r = req()
    assert re.fullmatch(r"req-inv1-[0-9a-f]{8}", r.id)
    assert (r.invitation_id, r.light, r.requested_by, r.created_at) == ("inv1", Light.ORANGE, "Anna Organiser", NOW)


def test_blank_reason_rejected():
    with pytest.raises(ApprovalError):
        request_approval("inv1", Light.ORANGE, "   ", "Anna", NOW)


@pytest.mark.parametrize("light", [Light.GREEN, Light.YELLOW])
def test_green_and_yellow_need_no_request(light):
    with pytest.raises(ApprovalError, match="Only orange and red cases need an approval."):
        request_approval("inv1", light, "reason", "Anna", NOW)
    with pytest.raises(ApprovalError, match="Only orange and red cases need an approval."):
        required_roles_for(light)


def test_red_needs_a_justification_of_20_characters():
    message = "Red cases need a written business justification of at least 20 characters."
    assert MIN_RED_JUSTIFICATION == 20
    for short in ("Speaker", "   ", "Keynote speaker 202   "):  # the last has 19 characters once stripped
        with pytest.raises(ApprovalError) as err:
            request_approval("inv1", Light.RED, short, "Anna", NOW)
        assert str(err.value) == message
    r = request_approval("inv1", Light.RED, "Keynote speaker 2026", "Anna", NOW)  # exactly 20
    assert r.reason == "Keynote speaker 2026"
    with pytest.raises(ApprovalError, match="A reason is required."):  # orange keeps the plain rule
        request_approval("inv1", Light.ORANGE, "  ", "Anna", NOW)


@pytest.mark.parametrize("name", ["", "   "])
def test_request_needs_the_requester_name(name):
    # review 2026-12-01: a blank sidebar name stored a request with no requester (R6 audit)
    with pytest.raises(ApprovalError, match="name"):
        request_approval("inv1", Light.ORANGE, "Speaker", name, NOW)


@pytest.mark.parametrize("name", ["", "   "])
def test_decision_needs_the_approver_name(name):
    with pytest.raises(ApprovalError, match="name") as err:
        decide(req(), [], name, Role.TEAM_LEAD, Decision.APPROVED, LATER)
    assert not isinstance(err.value, FourEyesViolation)


def test_requester_cannot_approve_own_request():
    with pytest.raises(FourEyesViolation):
        decide(req(), [], "Anna Organiser", Role.TEAM_LEAD, Decision.APPROVED, LATER)


def test_requester_check_ignores_case_and_surrounding_whitespace():
    with pytest.raises(FourEyesViolation):
        decide(req(), [], "  anna organiser ", Role.TEAM_LEAD, Decision.APPROVED, LATER)


def test_four_eyes_violation_is_an_approval_error():
    assert issubclass(FourEyesViolation, ApprovalError)


def test_the_organiser_role_cannot_decide():
    with pytest.raises(ApprovalError, match="This request needs Team Lead and Compliance, not Organiser."):
        decide(req(), [], "Olga Other", Role.ORGANISER, Decision.APPROVED, LATER)


def test_pending_until_both_roles_approve():
    r = req()
    d1 = decide(r, [], "Tom Teamlead", Role.TEAM_LEAD, Decision.APPROVED, LATER)
    assert (d1.request_id, d1.approver, d1.approver_role, d1.decision, d1.decided_at) == (
        r.id, "Tom Teamlead", Role.TEAM_LEAD, Decision.APPROVED, LATER)
    assert status_of(r, [d1]) == "pending" and missing_roles(r, [d1]) == (Role.COMPLIANCE,)
    d2 = decide(r, [d1], "Cora Compliance", Role.COMPLIANCE, Decision.APPROVED, LATER)
    assert status_of(r, [d1, d2]) == "approved" and missing_roles(r, [d1, d2]) == ()
    assert status_of(r, []) == "pending" and missing_roles(r, []) == (Role.TEAM_LEAD, Role.COMPLIANCE)


def test_compliance_may_approve_before_the_team_lead():
    r = req()
    d = decide(r, [], "Cora Compliance", Role.COMPLIANCE, Decision.APPROVED, LATER)
    assert status_of(r, [d]) == "pending" and missing_roles(r, [d]) == (Role.TEAM_LEAD,)


def test_one_rejection_rejects_the_request():
    r = req()
    rejected = decide(r, [], "Tom Teamlead", Role.TEAM_LEAD, Decision.REJECTED, LATER)
    assert status_of(r, [rejected]) == "rejected"
    with pytest.raises(ApprovalError, match="This request was rejected."):
        decide(r, [rejected], "Cora Compliance", Role.COMPLIANCE, Decision.APPROVED, LATER)
    approved = decide(r, [], "Tom Teamlead", Role.TEAM_LEAD, Decision.APPROVED, LATER)
    late = decide(r, [approved], "Cora Compliance", Role.COMPLIANCE, Decision.REJECTED, LATER)
    assert status_of(r, [approved, late]) == "rejected"


def test_same_person_cannot_give_both_approvals():
    r = req()
    d1 = decide(r, [], "Tom Teamlead", Role.TEAM_LEAD, Decision.APPROVED, LATER)
    with pytest.raises(FourEyesViolation, match="both approvals"):
        decide(r, [d1], " tom teamlead ", Role.COMPLIANCE, Decision.APPROVED, LATER)
    with pytest.raises(FourEyesViolation, match="The same person cannot give both approvals."):
        decide(r, [d1], "Tom Teamlead", Role.COMPLIANCE, Decision.REJECTED, LATER)


def test_same_role_cannot_decide_twice():
    r = req()
    d = decide(r, [], "Tom Teamlead", Role.TEAM_LEAD, Decision.APPROVED, LATER)
    with pytest.raises(ApprovalError, match="Team Lead has already decided this request."):
        decide(r, [d], "Tina Teamlead", Role.TEAM_LEAD, Decision.REJECTED, LATER)


def test_decisions_on_other_requests_do_not_count():
    r, other = req(), req(invitation="other")
    d_other = decide(other, [], "Tom Teamlead", Role.TEAM_LEAD, Decision.REJECTED, LATER)
    d = decide(r, [d_other], "Tom Teamlead", Role.TEAM_LEAD, Decision.APPROVED, LATER)
    assert status_of(r, [d_other, d]) == "pending"


def test_green_and_yellow_are_always_cleared():
    assert is_invitation_cleared("inv1", Light.GREEN, [], [])
    assert is_invitation_cleared("inv1", Light.YELLOW, [], [])


def test_orange_not_cleared_until_approved_and_rejection_does_not_clear():
    r = req()
    assert not is_invitation_cleared("inv1", Light.ORANGE, [r], [])
    rejected = decide(r, [], "Tom", Role.TEAM_LEAD, Decision.REJECTED, LATER)
    assert not is_invitation_cleared("inv1", Light.ORANGE, [r], [rejected])
    (first, _) = both(r)
    assert not is_invitation_cleared("inv1", Light.ORANGE, [r], [first])  # one of two approvals is not enough
    assert is_invitation_cleared("inv1", Light.ORANGE, [r], both(r))


def test_cleared_only_after_approval_at_or_above_current_light():
    r = req(Light.ORANGE)
    approved = both(r)
    assert is_invitation_cleared("inv1", Light.ORANGE, [r], approved)
    assert not is_invitation_cleared("inv1", Light.RED, [r], approved)  # light worsened
    red = req(Light.RED, now=LATER, reason="Keynote speaker on digital banking")
    red_ok = both(red, "Tina Teamlead", "Carl Compliance")
    assert is_invitation_cleared("inv1", Light.RED, [r, red], approved + red_ok)
    assert is_invitation_cleared("inv1", Light.ORANGE, [red], red_ok)  # RED approval covers ORANGE


def test_approval_of_another_invitation_does_not_clear():
    r = req(invitation="other")
    assert not is_invitation_cleared("inv1", Light.ORANGE, [r], both(r))


def test_two_requests_in_the_same_second_get_different_ids():
    assert req().id != req().id



def test_request_records_event_and_guest():
    # reviewer recommendation: the audit trail must not depend on the invitation id convention
    r = request_approval("inv1", Light.ORANGE, "Speaker", "Anna", NOW, event_id="e1", guest_id="g1")
    assert (r.event_id, r.guest_id) == ("e1", "g1")
