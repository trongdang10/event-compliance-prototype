import collections

import pytest

from eventcomp.generator import generate
from eventcomp.models import InvitationSource, InvitationStatus as St, Tier
from eventcomp.simulation import (TierMetrics, coefficient_of_variation, compare, fairness_report, gini,
                                  replay_fair, top_decile_share)


@pytest.fixture(scope="module")
def small_ds():
    return generate(42, scale=0.1)


@pytest.fixture(scope="module")
def replayed(small_ds):
    return replay_fair(small_ds, 2026)


def test_gini_and_cv_basics():
    assert gini([1, 1, 1, 1]) == 0.0 and coefficient_of_variation([2, 2]) == 0.0
    assert gini([0, 0, 0, 10]) == pytest.approx(0.75)
    assert coefficient_of_variation([0, 2]) == pytest.approx(1.0)  # population std 1 / mean 1


@pytest.mark.parametrize("values", [[], [0, 0, 0]])
def test_empty_and_all_zero_are_defined_as_zero(values):
    assert gini(values) == 0.0 and coefficient_of_variation(values) == 0.0 and top_decile_share(values) == 0.0


def test_top_decile_share():
    assert top_decile_share([10] + [0] * 9) == 1.0
    assert top_decile_share([5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5]) == pytest.approx(10 / 55)  # ceil(1.1) = 2 values


def test_replay_keeps_tier_counts_per_event(small_ds, replayed):
    def tier_counts(invs):
        counts = collections.defaultdict(collections.Counter)
        for i in invs:
            counts[i.event_id][small_ds.guest(i.guest_id).tier] += 1
        return counts

    real = [i for i in small_ds.invitations if small_ds.event(i.event_id).date.year == 2026]
    assert tier_counts(replayed) == tier_counts(real)


def test_replayed_invitations_are_registered_suggestions_without_duplicates(replayed):
    assert all(i.status == St.REGISTERED and i.was_registered and i.source == InvitationSource.SUGGESTION
               for i in replayed)
    assert len({(i.event_id, i.guest_id) for i in replayed}) == len(replayed)
    assert len({i.id for i in replayed}) == len(replayed)


def test_replay_is_deterministic(small_ds, replayed):
    assert replay_fair(small_ds, 2026) == replayed


def test_system_is_fairer_than_skewed_status_quo(small_ds):
    r = compare(small_ds, 2026)
    assert [m.tier for m in r["status_quo"]] == [m.tier for m in r["system"]] == list(Tier)
    for sq, sys in zip(r["status_quo"], r["system"]):
        assert isinstance(sq, TierMetrics)
        assert sys.gini <= sq.gini and sys.top10_share <= sq.top10_share and sys.cv <= sq.cv


def test_system_has_far_fewer_guests_over_their_limit_on_the_demo_dataset():
    # Full scale on purpose: at scale 0.1 the regional pools are too small for the event sizes,
    # so even fair picks must reuse guests who are already over their limit.
    r = compare(generate(42), 2026)
    status_quo = sum(m.over_limit for m in r["status_quo"])
    system = sum(m.over_limit for m in r["system"])
    assert system < status_quo / 2


def test_fairness_report_adds_the_distribution_of_invitations_per_guest(small_ds):
    # Dashboard chart: per tier, how many guests got 0, 1, 2, ... invitations in the year
    report = fairness_report(small_ds, 2026)
    assert report.metrics == compare(small_ds, 2026)
    real = collections.Counter(i.guest_id for i in small_ds.invitations
                               if small_ds.event(i.event_id).date.year == 2026)
    for tier in Tier:
        guests = [g for g in small_ds.guests if g.tier == tier]
        assert report.distribution["status_quo"][tier] == dict(collections.Counter(real[g.id] for g in guests))
        assert sum(report.distribution["system"][tier].values()) == len(guests)
