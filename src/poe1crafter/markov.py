"""Generic finite MDP / absorbing-Markov-chain solver.

This is the engine behind "how many steps (and how much currency) does it
take to craft this item". It's deliberately generic -- crafting.py builds
concrete instances of `MDP` out of real affix-pool probabilities, this
module just knows how to solve them.

Two solve modes, matching the two questions you actually want answered:

* `evaluate_policy` -- "if I always do X in state A, Y in state B, ...,
  what's the expected cost?" Exact, via the standard absorbing Markov
  chain fundamental-matrix identity: for transient-state transition
  block Q and cost vector c, expected cost-to-absorption is
  `(I - Q)^-1 @ c`.
* `value_iteration` -- "what's the *cheapest* sequence of actions?" This
  is the model-based-RL angle from the referenced dennybritz.com
  writeup: solve `V(s) = min_a [cost(s,a) + sum_s' P(s'|s,a) V(s')]` by
  iterating to a fixed point, which also hands back the optimal policy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Generic, Hashable, TypeVar

import numpy as np

State = TypeVar("State", bound=Hashable)
Action = TypeVar("Action", bound=Hashable)


@dataclass
class MDP(Generic[State, Action]):
    states: list[State]
    absorbing: set[State]
    actions: Callable[[State], list[Action]]
    transition: Callable[[State, Action], dict[State, float]]
    cost: Callable[[State, Action], float]

    def __post_init__(self) -> None:
        self._index = {s: i for i, s in enumerate(self.states)}

    def transient_states(self) -> list[State]:
        return [s for s in self.states if s not in self.absorbing]


def evaluate_policy(mdp: MDP[State, Action], policy: dict[State, Action]) -> dict[State, float]:
    """Exact expected cost-to-absorption under a fixed policy.

    Every non-absorbing state must have an action in `policy`. Raises
    ValueError if the induced chain doesn't reach an absorbing state with
    probability 1 from some state (expected cost would be infinite).
    """
    transient = mdp.transient_states()
    n = len(transient)
    if n == 0:
        return {s: 0.0 for s in mdp.absorbing}
    idx = {s: i for i, s in enumerate(transient)}

    Q = np.zeros((n, n))
    c = np.zeros(n)
    for s in transient:
        a = policy[s]
        c[idx[s]] = mdp.cost(s, a)
        for s_next, p in mdp.transition(s, a).items():
            if s_next in idx:
                Q[idx[s], idx[s_next]] += p

    I = np.eye(n)
    A = I - Q
    try:
        # Solve (I - Q) x = c directly rather than forming the explicit
        # inverse -- substantially better-conditioned for the large, sparse
        # transition matrices real crafting problems produce.
        expected_cost = np.linalg.solve(A, c)
    except np.linalg.LinAlgError as e:
        raise ValueError(
            "policy does not converge to an absorbing state with probability 1"
        ) from e

    # All costs are >= 0 and every state can reach absorption under a
    # proper policy, so a solution outside [0, huge] means (I - Q) was too
    # ill-conditioned to trust rather than a real answer -- surface that
    # instead of returning silently-wrong numbers (e.g. from float
    # cancellation in a near-singular solve).
    residual = np.max(np.abs(A @ expected_cost - c)) if n else 0.0
    if not np.all(np.isfinite(expected_cost)) or np.any(expected_cost < -1e-6) or residual > 1e-6 * max(1.0, np.max(np.abs(c)) * n):
        raise ValueError(
            "evaluate_policy: linear solve for expected cost is numerically "
            f"unreliable (residual={residual:.3g}); the policy may not be proper "
            "or the problem is too ill-conditioned to solve exactly"
        )

    result = {s: 0.0 for s in mdp.absorbing}
    for s in transient:
        result[s] = float(expected_cost[idx[s]])
    return result


def value_iteration(
    mdp: MDP[State, Action],
    tol: float = 1e-12,
    max_iter: int = 200_000,
) -> tuple[dict[State, float], dict[State, Action]]:
    """Minimum expected cost-to-absorption from every state, and the
    action that achieves it (the optimal crafting policy)."""
    V: dict[State, float] = {s: 0.0 for s in mdp.states}
    policy: dict[State, Action] = {}

    for _ in range(max_iter):
        delta = 0.0
        new_V = dict(V)
        for s in mdp.states:
            if s in mdp.absorbing:
                continue
            best_cost = None
            best_action = None
            for a in mdp.actions(s):
                exp_cost = mdp.cost(s, a) + sum(
                    p * V[s_next] for s_next, p in mdp.transition(s, a).items()
                )
                if best_cost is None or exp_cost < best_cost:
                    best_cost = exp_cost
                    best_action = a
            if best_cost is None:
                raise ValueError(f"state {s!r} has no available actions")
            new_V[s] = best_cost
            policy[s] = best_action
            delta = max(delta, abs(new_V[s] - V[s]))
        V = new_V
        if delta < tol:
            break
    else:
        raise RuntimeError(f"value iteration did not converge after {max_iter} iterations")

    return V, policy


def policy_iteration(
    mdp: MDP[State, Action],
    max_iter: int = 1000,
    initial_policy: dict[State, Action] | None = None,
) -> tuple[dict[State, float], dict[State, Action]]:
    """Same answer as `value_iteration` (minimum expected cost-to-absorption
    and the policy that achieves it), but via policy iteration: alternate
    an *exact* linear solve of the current policy's cost
    (`evaluate_policy`) with a one-step greedy improvement, until the
    policy stops changing.

    This is the right tool when a crafting strategy is "slow" (some
    target mod combo with low per-attempt hit probability): `value_iteration`
    is a synchronous fixed-point sweep, and its convergence rate degrades
    with the chain's mixing time, which can mean hundreds of thousands of
    iterations for a rare target. Policy iteration's linear solve doesn't
    care how rare the target is -- it converges in a handful of iterations
    regardless, since each step is exact rather than an approximation that
    slowly relaxes toward the fixed point.
    """
    transient = mdp.transient_states()
    if not transient:
        return {s: 0.0 for s in mdp.absorbing}, {}

    if initial_policy is not None:
        policy = dict(initial_policy)
    else:
        policy = {s: mdp.actions(s)[0] for s in transient}

    for _ in range(max_iter):
        V = evaluate_policy(mdp, policy)
        new_policy: dict[State, Action] = {}
        changed = False
        for s in transient:
            best_cost = None
            best_action = None
            for a in mdp.actions(s):
                exp_cost = mdp.cost(s, a) + sum(
                    p * V.get(s_next, 0.0) for s_next, p in mdp.transition(s, a).items()
                )
                if best_cost is None or exp_cost < best_cost - 1e-9:
                    best_cost = exp_cost
                    best_action = a
            new_policy[s] = best_action
            if best_action != policy[s]:
                changed = True
        policy = new_policy
        if not changed:
            return V, policy

    raise RuntimeError(f"policy iteration did not converge after {max_iter} iterations")


def geometric_expected_steps(p: float) -> float:
    """Expected number of i.i.d. Bernoulli(p) trials until the first
    success -- the closed form for "spam this one action until it hits",
    e.g. Chaos Orb spam for a fixed target-mod combo. Equivalent to
    solving the trivial 2-state (fail/success) absorbing chain."""
    if p <= 0:
        return float("inf")
    return 1.0 / p
