import pytest

from tradutor_pgn.review_session import ReviewSession


def test_goal_and_distinct_verifications_are_session_local():
    session = ReviewSession()
    session.record_verification(3)
    assert session.count == 0
    session.set_goal(2)
    session.record_verification(3)
    session.record_verification(3)
    session.record_verification(4)
    assert session.count == 2 and session.goal == 2 and session.remaining == 0
    session.set_goal(3)
    assert session.count == 2 and session.remaining == 1
    session.reset()
    assert session.count == 0 and session.goal is None


@pytest.mark.parametrize("value", [0, -1, 10001, True, 1.5, "5"])
def test_invalid_goals_are_rejected_without_resetting_session(value):
    session = ReviewSession()
    session.set_goal(5)
    session.record_verification(1)
    with pytest.raises(ValueError):
        session.set_goal(value)
    assert session.goal == 5 and session.count == 1


def test_session_snapshot_round_trips_and_remains_independent():
    original = ReviewSession()
    original.set_goal(5)
    original.record_verification(3)
    saved = original.snapshot()
    original.record_verification(4)
    restored = ReviewSession.from_snapshot(saved)
    assert restored.goal == 5 and restored.count == 1
    restored.record_verification(3)
    assert restored.count == 1
    restored.record_verification(4)
    assert restored.count == 2


@pytest.mark.parametrize("snapshot", [None, {}, {"version": 1, "goal": True, "verified_ids": []},
    {"version": 1, "goal": None, "verified_ids": [1]},
    {"version": 1, "goal": 2, "verified_ids": [1, 1]},
    {"version": 1, "goal": 2, "verified_ids": [False]},
    {"version": 2, "goal": 2, "verified_ids": []}])
def test_invalid_session_snapshots_are_rejected(snapshot):
    with pytest.raises(ValueError):
        ReviewSession.from_snapshot(snapshot)
