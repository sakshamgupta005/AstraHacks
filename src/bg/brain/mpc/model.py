"""Scenario MILP for one station's charging, solved with HiGHS (scipy.optimize.milp).

Solver choice (benchmark, 40-pack station, 10 chargers, 12-24 h, 10-20 scenarios, one
thread): with every variable integer, HiGHS took 7-20 s and CP-SAT 10-32 s (same optimum;
CP-SAT hit its limit once). With the recourse continuous (below) HiGHS takes about 0.5-2 s;
CP-SAT has no continuous variables, so HiGHS is kept and CP-SAT is not wired in.

Structure borrowed from EV2Gym's MPC baselines (ev2gym/baselines/mpc/mpc.py): rebuild the
state each call, build the horizon problem, apply only the first step, fall back to a safe
action when the solve fails. EV2Gym knows arrivals; here demand comes from N scenarios
drawn from Guardian's own forecast (`sample_demand_scenarios`), so the plan never sees the
future.

Horizon T slots of `slot_min` minutes, scenarios k = 1..K (equal weight). Variables:
- x[d,s] integer: how many waiting packs of charge class d (d slots to full) start at
  slot s (each class at most its count; interchangeable packs, so no per-pack variables);
- per scenario: h[k,t] packs handed out (<= demand), r[k,t] returned packs started on
  charge (full L slots later; recourse, chosen knowing the scenario), F[k,t] full packs on
  the shelf at the end of slot t. The recourse (h, r, F) is continuous: only the starts,
  which are what gets applied, are integer.
Constraints:
- stock: F[k,t] = F[k,t-1] + finishing_now[t] + sum_i x[i,t-d_i] + r[k,t-L] - h[k,t], F >= 0;
- returns: a pack handed out comes back empty at once; sum_{<=t} r <= sum_{<=t} h;
- chargers: busy_now[t] + packs of x and r charging at t <= chargers, every scenario;
- rush lock (optional): in rush slots, the present packs finished by t >= what the
  baseline (every pack on charge as soon as a charger is free) would have finished.
Objective per scenario (INR): hold * sum_t F[k,t] + stockout * sum_t (D[k,t] - h[k,t]).
`hold` = wear of one pack sitting full instead of at its return charge for one slot, from the
ledger estimator at the current temperature: the piecewise-linear wear model is "linear
in full-pack-slots, one slope per temperature" (cycle wear is the same whatever the start
time, so it drops out). Partial packs count as stockouts (only full packs serve).
Risk: CVaR_alpha over scenario costs (alpha = 0: expected cost; 0.8: mean of the worst 20 %).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np


@dataclass
class StationState:
    """Observable state of one station at plan time (slots from now)."""

    chargers: int
    full_now: int
    finishing: list[int]  # slot at which each pack now charging becomes full
    waiting_slots: list[int]  # slots to full for each waiting pack (same order as ids)
    waiting_ids: list[int]
    return_slots: int  # slots to charge a returned pack


@dataclass
class Knobs:
    horizon_slots: int = 48  # 12 h of 15-min slots
    slot_min: float = 15.0
    n_scenarios: int = 20
    stockout_rupees: float = 60.0
    risk_alpha: float = 0.0
    rush_lock: bool = True
    time_limit_s: float = 5.0


@dataclass
class Model:
    """Sparse MILP: min c.x  s.t.  row_lb <= A x <= row_ub, var bounds, integrality."""

    c: list[float] = field(default_factory=list)
    lb: list[float] = field(default_factory=list)
    ub: list[float] = field(default_factory=list)
    integer: list[int] = field(default_factory=list)
    rows: list[dict[int, float]] = field(default_factory=list)
    rlb: list[float] = field(default_factory=list)
    rub: list[float] = field(default_factory=list)

    def var(self, lb: float, ub: float, integer: bool, cost: float = 0.0) -> int:
        self.c.append(cost)
        self.lb.append(lb)
        self.ub.append(ub)
        self.integer.append(int(integer))
        return len(self.c) - 1

    def row(self, coef: dict[int, float], lb: float, ub: float) -> None:
        self.rows.append(coef)
        self.rlb.append(lb)
        self.rub.append(ub)


def baseline_finished(st: StationState, T: int) -> np.ndarray:
    """Present packs finished by slot t if every waiting pack goes on charge as soon as a
    charger is free (fullest first), as the baseline does."""
    free_at = sorted([0] * max(st.chargers - len(st.finishing), 0) + list(st.finishing))
    free_at = free_at[: st.chargers]
    done = np.zeros(T, dtype=int)
    for d in sorted(st.waiting_slots):
        if not free_at:
            break
        s = free_at.pop(0)
        e = s + d
        if e < T:
            done[e:] += 1
        free_at.append(e)
        free_at.sort()
    return done


def build(st: StationState, D: np.ndarray, hold: float, rush: np.ndarray, k: Knobs):
    """D: (K, T) integer demand per slot. rush: (T,) bool. Returns (model, x index)."""
    K, T = D.shape
    m = Model()
    fin = np.zeros(T, dtype=int)
    busy = np.zeros(T, dtype=int)
    for e in st.finishing:
        if e < T:
            fin[e] += 1
        busy[: min(e, T)] += 1
    # packs with the same slots-to-full are interchangeable: x[d, s] = how many of them
    # start at slot s (integer); far fewer, symmetry-free variables than one per pack
    cls: dict[int, int] = {}
    for d in st.waiting_slots:
        cls[d] = cls.get(d, 0) + 1
    x = {}
    for d, cnt in cls.items():
        for s in range(T - d):  # finishing after the horizon is the same as not starting
            x[d, s] = m.var(0, cnt, True)
        if T - d > 0:
            m.row({x[d, s]: 1.0 for s in range(T - d)}, 0, cnt)
    L = st.return_slots
    ends: list[list[int]] = [[] for _ in range(T)]  # x vars whose pack is full at slot t
    on: list[list[int]] = [[] for _ in range(T)]  # x vars whose pack charges during slot t
    for (d, s), v in x.items():
        ends[s + d].append(v)
        for t in range(s, s + d):
            on[t].append(v)
    cost_vars = []
    for q in range(K):
        # recourse is continuous (LP relaxation of the scenario's own decisions): only the
        # starts are integer, which is what gets applied
        h = [m.var(0, float(D[q, t]), False) for t in range(T)]
        r = [m.var(0, float(D[q].sum()), False) for t in range(T)]
        F = [m.var(0, np.inf, False) for t in range(T)]
        for t in range(T):
            coef = {F[t]: 1.0, h[t]: 1.0}
            if t:
                coef[F[t - 1]] = -1.0
            for v in ends[t]:
                coef[v] = -1.0
            if t - L >= 0:
                coef[r[t - L]] = -1.0
            rhs = float(fin[t] + (st.full_now if t == 0 else 0))
            m.row(coef, rhs, rhs)
            m.row(
                {**{r[u]: 1.0 for u in range(t + 1)}, **{h[u]: -1.0 for u in range(t + 1)}},
                -np.inf,
                0,
            )
            ch = dict.fromkeys(on[t], 1.0)
            ch.update({r[u]: 1.0 for u in range(max(0, t - L + 1), t + 1)})
            m.row(ch, -np.inf, float(st.chargers - busy[t]))
        # scenario cost as a variable: cost_q = hold*sum F + P*sum(D - h)
        cq = m.var(-np.inf, np.inf, False)
        coef = {
            cq: 1.0,
            **{F[t]: -hold for t in range(T)},
            **{h[t]: k.stockout_rupees for t in range(T)},
        }
        rhs = k.stockout_rupees * float(D[q].sum())
        m.row(coef, rhs, rhs)
        cost_vars.append(cq)
    if k.rush_lock and rush.any():
        base = baseline_finished(st, T)
        for t in np.flatnonzero(rush):
            coef = {v: 1.0 for (d, s), v in x.items() if s + d <= t}
            need = float(base[t])
            if need > 0 and coef:
                m.row(coef, need, np.inf)  # baseline's finished count is always reachable
    if k.risk_alpha <= 0:
        for cq in cost_vars:
            m.c[cq] = 1.0 / K
    else:  # CVaR: eta + 1/((1-a)K) sum z_q, z_q >= cost_q - eta
        eta = m.var(-np.inf, np.inf, False, 1.0)
        for cq in cost_vars:
            z = m.var(0, np.inf, False, 1.0 / ((1.0 - k.risk_alpha) * K))
            m.row({z: 1.0, cq: -1.0, eta: 1.0}, 0, np.inf)
    return m, x


def solve(m: Model, k: Knobs) -> tuple[np.ndarray | None, float]:
    t0 = time.perf_counter()
    sol = _highs(m, k)
    return sol, time.perf_counter() - t0


def _highs(m: Model, k: Knobs):
    from scipy.optimize import Bounds, LinearConstraint, milp
    from scipy.sparse import coo_array

    r, c, v = [], [], []
    for i, row in enumerate(m.rows):
        for j, a in row.items():
            r.append(i)
            c.append(j)
            v.append(a)
    A = coo_array((v, (r, c)), shape=(len(m.rows), len(m.c))).tocsr()
    res = milp(
        np.asarray(m.c),
        constraints=LinearConstraint(A, m.rlb, m.rub),
        integrality=np.asarray(m.integer),
        bounds=Bounds(m.lb, m.ub),
        options={"time_limit": k.time_limit_s, "mip_rel_gap": 1e-3},
    )
    return res.x if res.x is not None else None
