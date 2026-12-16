"""Per-driver price belief (B2, ADR 013).

A driver's price theta is the coins per minute of inconvenience he needs before he says
yes. For an ask worth m minutes and an offer of c coins,
    P(yes) = sigmoid((c - theta * m) * v / s)
v = rupees per coin (the company's own redemption value), s = response noise in rupees
(an assumption). The belief over log(theta) is kept on a grid per driver, starts from a
population prior and is updated by Bayes' rule on every yes/no. Offers are chosen by
Thompson sampling: draw a theta from the belief, offer enough for the target acceptance.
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
        lp = -0.5 * ((self.grid - prior_mean_log) / prior_sd_log) ** 2
        self.logp = np.tile(lp - lp.max(), (n, 1))
        self.k = coin_rupees / noise_rupees  # logit units per coin
        self.n_obs = np.zeros(n, dtype=np.int32)

    def _post(self, d: int) -> np.ndarray:
        p = np.exp(self.logp[d] - self.logp[d].max())
        return p / p.sum()

    def update(self, d: int, coins: float, minutes: float, yes: bool) -> None:
        pr = _sig((coins - self.theta * minutes) * self.k)
        self.logp[d] += np.log(np.clip(pr if yes else 1.0 - pr, 1e-12, 1.0))
        self.logp[d] -= self.logp[d].max()
        self.n_obs[d] += 1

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
