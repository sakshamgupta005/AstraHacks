"""Per-driver price belief (B2, ADR 013 as amended in Session 8).

A driver's price theta is the coins per minute of inconvenience he needs before he says
yes. For an ask worth m minutes and an offer of c coins,
    P(yes) = sigmoid((c - theta * m) * v / s)
v = rupees per coin (the company's own redemption value), s = response noise in rupees
(an assumption). The belief over log(theta) is kept on a grid per driver as
    prior (his group's estimate) x his own answers (likelihood).
Amendments (Session 8):
  - grouped prior: drivers in one group (vehicle type x shift x home station) share
    information; each starts from his group's estimate and moves away as his own answers
    come in (`set_group_priors`);
  - recency: older answers count less (`forget`, a daily factor), so the belief follows a
    driver whose willingness changes.
Offers use Thompson sampling: draw a theta from the belief, offer enough for the target
acceptance.
"""

from __future__ import annotations

import numpy as np


def _sig(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(x, -40.0, 40.0)))


class PriceBelief:
    def __init__(
        self,
        n: int,
        prior_mean_log: float,
        prior_sd_log: float,
        coin_rupees: float,
        noise_rupees: float,
        lo: float = 0.2,
        hi: float = 2000.0,
        k: int = 161,
    ) -> None:
        self.grid = np.linspace(np.log(lo), np.log(hi), k)
        self.theta = np.exp(self.grid)
        self.pop_mean, self.pop_sd = prior_mean_log, prior_sd_log
        self.prior_mean = np.full(n, prior_mean_log)
        self.prior_sd = np.full(n, prior_sd_log)
        self.loglik = np.zeros((n, k))
        self.k = coin_rupees / noise_rupees  # logit units per coin
        self.n_obs = np.zeros(n, dtype=np.int32)
        self.weight = np.zeros(n)  # effective number of answers after forgetting

    # ---------------------------------------------------------------- posterior

    def _logprior(self, d) -> np.ndarray:
        m = np.atleast_1d(self.prior_mean[d])[:, None]
        s = np.atleast_1d(self.prior_sd[d])[:, None]
        return -0.5 * ((self.grid[None, :] - m) / s) ** 2

    def post_all(self) -> np.ndarray:
        lp = self.loglik + self._logprior(slice(None))
        p = np.exp(lp - lp.max(axis=1, keepdims=True))
        return p / p.sum(axis=1, keepdims=True)

    def _post(self, d: int) -> np.ndarray:
        lp = self.loglik[d] + self._logprior(d)[0]
        p = np.exp(lp - lp.max())
        return p / p.sum()

    def update(self, d: int, coins: float, minutes: float, yes: bool) -> None:
        pr = _sig((coins - self.theta * minutes) * self.k)
        self.loglik[d] += np.log(np.clip(pr if yes else 1.0 - pr, 1e-12, 1.0))
        self.loglik[d] -= self.loglik[d].max()
        self.n_obs[d] += 1
        self.weight[d] += 1.0

    def forget(self, lam: float) -> None:
        """Recency: every stored answer's weight is multiplied by lam (once a day)."""
        if lam < 1.0:
            self.loglik *= lam
            self.weight *= lam

    def set_group_priors(self, group: np.ndarray, sd_within: float) -> None:
        """Each driver's prior = his group's pooled estimate (population prior x the
        group's answers), with the within-group spread `sd_within`."""
        pop = -0.5 * ((self.grid - self.pop_mean) / self.pop_sd) ** 2
        for g in np.unique(group):
            m = group == g
            if self.weight[m].sum() < 1.0:
                continue
            lp = pop + self.loglik[m].sum(axis=0)
            p = np.exp(lp - lp.max())
            p /= p.sum()
            mu = float(p @ self.grid)
            sd_g = float(np.sqrt(max(p @ (self.grid - mu) ** 2, 0.0)))
            self.prior_mean[m] = mu
            self.prior_sd[m] = float(np.hypot(sd_within, sd_g))

    # ---------------------------------------------------------------- summaries

    def mean_log(self, d: int) -> float:
        return float(self._post(d) @ self.grid)

    def sd_log(self, d: int) -> float:
        p = self._post(d)
        m = p @ self.grid
        return float(np.sqrt(max(p @ (self.grid - m) ** 2, 0.0)))

    def median(self, d: int) -> float:
        c = np.cumsum(self._post(d))
        return float(self.theta[int(np.searchsorted(c, 0.5))])

    def quantile(self, d: int, q: float) -> float:
        c = np.cumsum(self._post(d))
        return float(self.theta[min(int(np.searchsorted(c, q)), len(c) - 1)])

    def sample(self, d: int, rng: np.random.Generator) -> float:
        return float(rng.choice(self.theta, p=self._post(d)))

    def coins_for(self, theta: float, minutes: float, p_target: float) -> int:
        """Coins that give acceptance p_target if the price is theta."""
        return int(np.ceil(theta * minutes + np.log(p_target / (1 - p_target)) / self.k))

    def p_yes(self, d: int, coins: float, minutes: float) -> float:
        return float(self._post(d) @ _sig((coins - self.theta * minutes) * self.k))
