import pytest

from poe1crafter.markov import (
    MDP,
    evaluate_policy,
    geometric_expected_steps,
    policy_iteration,
    value_iteration,
)


def _geometric_mdp(p: float) -> MDP:
    return MDP(
        states=["start", "done"],
        absorbing={"done"},
        actions=lambda s: ["flip"],
        transition=lambda s, a: {"done": p, "start": 1 - p},
        cost=lambda s, a: 1.0,
    )


def test_evaluate_policy_matches_geometric_formula():
    p = 0.25
    mdp = _geometric_mdp(p)
    V = evaluate_policy(mdp, {"start": "flip"})
    assert V["start"] == pytest.approx(geometric_expected_steps(p))
    assert V["done"] == 0.0


def test_value_iteration_picks_cheaper_in_expectation_action():
    # "cheap" costs 1/attempt at 10% hit rate (E=10); "fast" costs 5/attempt
    # at 90% hit rate (E=5.56) -- fast should win despite the higher sticker
    # price per attempt.
    mdp = MDP(
        states=["start", "done"],
        absorbing={"done"},
        actions=lambda s: ["cheap", "fast"],
        transition=lambda s, a: {"cheap": {"done": 0.1, "start": 0.9}, "fast": {"done": 0.9, "start": 0.1}}[a],
        cost=lambda s, a: {"cheap": 1.0, "fast": 5.0}[a],
    )
    V, policy = value_iteration(mdp)
    assert policy["start"] == "fast"
    assert V["start"] == pytest.approx(5.0 / 0.9, rel=1e-6)


def test_policy_iteration_matches_value_iteration():
    mdp = MDP(
        states=["start", "done"],
        absorbing={"done"},
        actions=lambda s: ["cheap", "fast"],
        transition=lambda s, a: {"cheap": {"done": 0.1, "start": 0.9}, "fast": {"done": 0.9, "start": 0.1}}[a],
        cost=lambda s, a: {"cheap": 1.0, "fast": 5.0}[a],
    )
    V_vi, policy_vi = value_iteration(mdp)
    V_pi, policy_pi = policy_iteration(mdp, initial_policy={"start": "cheap"})
    assert policy_pi["start"] == policy_vi["start"]
    assert V_pi["start"] == pytest.approx(V_vi["start"], rel=1e-6)


def test_policy_iteration_converges_fast_for_low_probability_events():
    # This is the regression case that motivated policy_iteration existing
    # at all: value_iteration's synchronous sweep needs ~1/p iterations to
    # converge, which is impractically slow for rare targets; policy
    # iteration's exact linear solve doesn't care how rare the event is.
    p = 1e-4
    mdp = _geometric_mdp(p)
    V, policy = policy_iteration(mdp, initial_policy={"start": "flip"})
    assert V["start"] == pytest.approx(geometric_expected_steps(p), rel=1e-6)


def test_evaluate_policy_rejects_improper_policy():
    # A policy that never leaves "start" has infinite expected cost --
    # evaluate_policy must raise rather than silently returning garbage.
    mdp = MDP(
        states=["start", "done"],
        absorbing={"done"},
        actions=lambda s: ["loop"],
        transition=lambda s, a: {"start": 1.0},
        cost=lambda s, a: 1.0,
    )
    with pytest.raises(ValueError):
        evaluate_policy(mdp, {"start": "loop"})


def test_geometric_expected_steps():
    assert geometric_expected_steps(1.0) == 1.0
    assert geometric_expected_steps(0.5) == 2.0
    assert geometric_expected_steps(0.0) == float("inf")
