"""B1 forecasts, each against a simple baseline on held-out days (the last week).

Inputs are operator data only: swap records (time, driver, station, packs, charge in),
offers (coins, ask, yes/no) and pack telemetry (BMS SoH estimate, cycles, charge,
temperature). Models are small and explainable: LightGBM for counts and times, logistic
regression for acceptance. A forecast that does not beat its baseline is not used.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TypedDict

import lightgbm as lgb
import numpy as np
from scipy.stats import poisson
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler


class _LightGBMDefaults(TypedDict):
    n_estimators: int
    learning_rate: float
    num_leaves: int
    min_child_samples: int
    verbose: int


LGB: _LightGBMDefaults = {
    "n_estimators": 200,
    "learning_rate": 0.05,
    "num_leaves": 15,
    "min_child_samples": 40,
    "verbose": -1,
}


@dataclass
class Visits:
    """Swap records: one row per visit (a pair counts once)."""

    t_h: np.ndarray  # hours since the run start (local clock aligned)
    drv: np.ndarray
    st: np.ndarray
    soc_in: np.ndarray
    k: np.ndarray  # packs handed over (2 = e-rickshaw pair)
    home: np.ndarray  # registered station per driver
    n_st: int
    hod0: float  # local hour of day at t_h = 0


def _imp(names, model) -> dict[str, float]:
    g = model.booster_.feature_importance("gain")
    g = g / max(g.sum(), 1e-9)
    return {
        n: round(float(x), 3) for n, x in sorted(zip(names, g, strict=True), key=lambda t: -t[1])
    }


# ---------------------------------------------------------------- 1 station demand


def station_demand(v: Visits, days: int, test_from_day: int) -> dict:
    """Hourly visits per station and type (pairs, singles); 12 h ahead, P50 and P90.
    Baseline: the same hour last week (P90 baseline: Poisson 90 % point around it)."""
    H = days * 24
    y = np.zeros((2, v.n_st, H))
    hh = np.floor(v.t_h).astype(int)
    m = hh < H
    np.add.at(y, ((v.k[m] == 1).astype(int), v.st[m], hh[m]), 1.0)  # 0 pairs, 1 singles
    rows, tgt, base, meta = [], [], [], []
    for typ in (0, 1):
        for s in range(v.n_st):
            ys = y[typ, s]
            if ys[: test_from_day * 24].sum() < 5:
                continue
            for t0 in range(7 * 24 + 3, H - 11):
                recent = ys[t0 - 3 : t0].sum()
                for lead in range(12):
                    t = t0 + lead
                    lags = [ys[t - 24 * j] for j in range(1, 8) if t - 24 * j < t0]
                    hod = (v.hod0 + t) % 24
                    rows.append(
                        [
                            typ,
                            hod,
                            lead,
                            ys[t - 168],
                            ys[t - 24] if t - 24 < t0 else np.nan,
                            np.mean(lags),
                            recent,
                            ys[:t0].mean() * 24,
                        ]
                    )
                    tgt.append(ys[t])
                    base.append(ys[t - 168])
                    meta.append((typ, t // 24))
    X, Y, B = np.array(rows), np.array(tgt), np.array(base)
    typ, day = np.array(meta).T
    names = [
        "type",
        "hour of day",
        "hours ahead",
        "same hour last week",
        "same hour yesterday",
        "same hour, 7-day mean",
        "last 3 h",
        "station daily mean",
    ]
    tr, te = day < test_from_day, day >= test_from_day
    q50 = lgb.LGBMRegressor(objective="quantile", alpha=0.5, **LGB).fit(X[tr], Y[tr])
    q90 = lgb.LGBMRegressor(objective="quantile", alpha=0.9, **LGB).fit(X[tr], Y[tr])
    p50, p90 = np.maximum(q50.predict(X[te]), 0), np.maximum(q90.predict(X[te]), 0)
    b90 = poisson.ppf(0.9, np.maximum(B[te], 0.5))
    out = {}
    for t_, name in ((0, "pairs"), (1, "singles")):
        k = typ[te] == t_
        if not k.any():
            continue
        out[name] = {
            "model_mae": float(np.mean(np.abs(p50[k] - Y[te][k]))),
            "base_mae": float(np.mean(np.abs(B[te][k] - Y[te][k]))),
            "model_p90_cov": float(np.mean(Y[te][k] <= p90[k])),
            "base_p90_cov": float(np.mean(Y[te][k] <= b90[k])),
            "n": int(k.sum()),
        }
    out["importance"] = _imp(names, q50)
    return out


# ---------------------------------------------------------------- 2 driver next swap


def next_swap(v: Visits, test_from_day: int, st_lat: np.ndarray, st_lon: np.ndarray) -> dict:
    """For each swap, predict the driver's next one from his history so far: station
    (top-1/top-3) and time. Baseline: his most frequent station; time = his usual swap
    hour (the next one after now)."""
    order = np.lexsort((v.t_h, v.drv))
    D, T, S, K = v.drv[order], v.t_h[order], v.st[order], v.k[order]
    dist = np.hypot(st_lat[:, None] - st_lat[None], (st_lon[:, None] - st_lon[None]) * 0.877) * 111
    feats, labels, groups, cand_meta, trows, tlab, tmeta, base = [], [], [], [], [], [], [], []
    start = np.r_[0, np.nonzero(np.diff(D))[0] + 1, len(D)]
    for a, b in zip(start[:-1], start[1:], strict=True):
        d = int(D[a])
        for i in range(a + 3, b):
            prev = slice(a, i)
            t_issue, s_last = T[i - 1], int(S[i - 1])
            day = int(T[i] // 24)
            hist_s = S[prev]
            hist_h = (v.hod0 + T[prev]) % 24
            cnt = np.bincount(hist_s, minlength=v.n_st).astype(float)
            share = cnt / cnt.sum()
            gaps = np.diff(T[prev])
            gaps = gaps[gaps > 0.5]
            med_gap = float(np.median(gaps)) if len(gaps) else 6.0
            usual = np.sort(np.unique(np.round(hist_h)))
            h_issue = (v.hod0 + t_issue) % 24
            nxt = [(u - h_issue) % 24 for u in usual if (u - h_issue) % 24 >= 1.0]
            base_dt = min(nxt) if nxt else 24.0
            # time model rows
            spread = float(np.std(gaps)) if len(gaps) > 1 else 3.0
            trows.append([med_gap, h_issue, float(K[i - 1]), base_dt, float(i - a), spread])
            tlab.append(T[i] - t_issue)
            tmeta.append(day)
            base.append((int(np.argmax(cnt)), list(np.argsort(-cnt)[:3]), base_dt))
            # station candidates
            hour_t = (h_issue + med_gap) % 24
            near_h = np.abs(((hist_h - hour_t + 12) % 24) - 12) <= 2
            cnt_h = np.bincount(hist_s[near_h], minlength=v.n_st).astype(float)
            share_h = cnt_h / max(cnt_h.sum(), 1)
            cands = set(np.nonzero(cnt)[0]) | {int(v.home[d])} | set(np.argsort(dist[s_last])[:3])
            for c in cands:
                feats.append(
                    [
                        share[c],
                        share_h[c],
                        float(c == v.home[d]),
                        float(c == s_last),
                        dist[s_last, c],
                        cnt.sum(),
                    ]
                )
                labels.append(float(c == S[i]))
                cand_meta.append((len(groups), c))
            groups.append(day)
    F, L = np.array(feats), np.array(labels)
    gid = np.array([g for g, _ in cand_meta])
    cid = np.array([c for _, c in cand_meta])
    gday = np.array(groups)
    tr = gday[gid] < test_from_day
    names = [
        "share of his swaps there",
        "share at that hour",
        "registered station",
        "same as last swap",
        "km from last swap",
        "swaps known",
    ]
    clf = lgb.LGBMClassifier(**LGB).fit(F[tr], L[tr])
    score = clf.predict_proba(F)[:, 1]
    test_g = np.nonzero(gday >= test_from_day)[0]
    hit1 = hit3 = b1 = b3 = 0
    truth_st = {}
    for g, c, lab in zip(gid, cid, L, strict=True):
        if lab:
            truth_st[g] = c
    by_g: dict[int, list] = {}
    for j, g in enumerate(gid):
        by_g.setdefault(int(g), []).append((score[j], int(cid[j])))
    for g in test_g:
        ranked = [c for _, c in sorted(by_g[g], reverse=True)]
        true_s = truth_st.get(int(g), -1)
        hit1 += ranked[0] == true_s
        hit3 += true_s in ranked[:3]
        b1 += base[g][0] == true_s
        b3 += true_s in base[g][1]
    n = max(len(test_g), 1)
    TR, TL, TM = np.array(trows), np.array(tlab), np.array(tmeta)
    ttr, tte = test_from_day > TM, test_from_day <= TM
    tnames = [
        "his median gap",
        "hour now",
        "packs",
        "hours to his usual hour",
        "swaps known",
        "gap spread",
    ]
    reg = lgb.LGBMRegressor(objective="l1", **LGB).fit(TR[ttr], TL[ttr])
    # P10-P90 window, calibrated by split conformal (CQR) on the most recent training
    # days: quantiles fitted on the earlier days are scored on the last 3 training days and
    # widened by the 80 % quantile of those misses (recent days, because habits drift)
    fit_ = ttr & (test_from_day - 3 > TM)
    cal = ttr & ~fit_
    lo = lgb.LGBMRegressor(objective="quantile", alpha=0.1, **LGB).fit(TR[fit_], TL[fit_])
    hi = lgb.LGBMRegressor(objective="quantile", alpha=0.9, **LGB).fit(TR[fit_], TL[fit_])
    miss = np.maximum(lo.predict(TR[cal]) - TL[cal], TL[cal] - hi.predict(TR[cal]))
    q = float(np.quantile(miss, 0.8)) if cal.any() else 0.0
    raw = (TL[tte] >= lo.predict(TR[tte])) & (TL[tte] <= hi.predict(TR[tte]))
    pt = reg.predict(TR[tte])
    bt = np.array([b[2] for b in base])[tte]
    win = (TL[tte] >= lo.predict(TR[tte]) - q) & (TL[tte] <= hi.predict(TR[tte]) + q)
    return {
        "top1": hit1 / n,
        "top3": hit3 / n,
        "base_top1": b1 / n,
        "base_top3": b3 / n,
        "time_mae_min": float(np.mean(np.abs(pt - TL[tte])) * 60),
        "base_time_mae_min": float(np.mean(np.abs(bt - TL[tte])) * 60),
        "window_cover_p10_p90": float(win.mean()),
        "window_cover_raw": float(raw.mean()),
        "window_widen_h": q,
        "n": int(n),
        "importance_station": _imp(names, clf),
        "importance_time": _imp(tnames, reg),
    }


# ---------------------------------------------------------------- 3 offer acceptance


def offer_acceptance(offers: list[dict], test_from_day: int) -> dict:
    """P(yes) for a driver x offer. Baseline: population average by offer size (quintile
    of coins, fitted on the training days)."""
    offers = sorted(offers, key=lambda o: o["t"])
    seen: dict[int, list[int]] = {}
    X, y, day, coins = [], [], [], []
    for o in offers:
        h = seen.setdefault(o["driver"], [0, 0])
        rate = (h[0] + 1) / (h[0] + h[1] + 2)
        mins = max(o["minutes_est"], 0.1)
        X.append(
            [
                np.log(o["coins"] / mins),
                np.log(mins),
                float(o["kind"] == "redirect"),
                float(o["kind"] == "lookahead"),
                float(o["segment"]),
                o["hour"],
                np.log1p(h[0] + h[1]),
                rate,
                float(o.get("drain_ratio", 1.0)),
            ]
        )
        y.append(int(o["accepted"]))
        day.append(o["day"])
        coins.append(o["coins"])
        h[0 if o["accepted"] else 1] += 1
    X, y, day, coins = np.array(X), np.array(y), np.array(day), np.array(coins)
    tr, te = day < test_from_day, day >= test_from_day
    if tr.sum() < 50 or te.sum() < 20:
        return {"n_train": int(tr.sum()), "n_test": int(te.sum()), "note": "too few offers"}
    sc = StandardScaler().fit(X[tr])
    lr = LogisticRegression(max_iter=500).fit(sc.transform(X[tr]), y[tr])
    p = np.clip(lr.predict_proba(sc.transform(X[te]))[:, 1], 1e-4, 1 - 1e-4)
    edges = np.quantile(coins[tr], [0.2, 0.4, 0.6, 0.8])
    bin_tr, bin_te = np.digitize(coins[tr], edges), np.digitize(coins[te], edges)
    rate = np.array(
        [y[tr][bin_tr == b].mean() if (bin_tr == b).any() else y[tr].mean() for b in range(5)]
    )
    pb = np.clip(rate[bin_te], 1e-4, 1 - 1e-4)

    def ll(q):
        return float(-np.mean(y[te] * np.log(q) + (1 - y[te]) * np.log(1 - q)))

    def ece(q):
        b = np.minimum((q * 10).astype(int), 9)
        return float(
            sum(
                abs(q[b == i].mean() - y[te][b == i].mean()) * (b == i).mean()
                for i in range(10)
                if (b == i).any()
            )
        )

    names = [
        "coins per minute asked",
        "minutes asked",
        "redirect now",
        "look-ahead",
        "two-wheeler",
        "hour",
        "offers he has seen",
        "his yes rate so far",
        "today's drain vs normal",
    ]
    return {
        "logloss": ll(p),
        "base_logloss": ll(pb),
        "ece": ece(p),
        "base_ece": ece(pb),
        "n_train": int(tr.sum()),
        "n_test": int(te.sum()),
        "yes_rate_test": float(y[te].mean()),
        "coefficients": {n: round(float(c), 3) for n, c in zip(names, lr.coef_[0], strict=True)},
    }


# ---------------------------------------------------------------- 4 pack remaining life


def remaining_life(
    bms: np.ndarray, fec: np.ndarray, soc: np.ndarray, temp: np.ndarray, test_from_day: int
) -> dict:
    """Days to 80 % health at the end of the data, from telemetry only.
    Baseline: straight line through the pack's own BMS SoH history. Model: LightGBM fitted
    on every pack's weekly BMS change (noisy but unbiased) against that week's usage
    (cycles, mean charge, temperature, health level); the pack's own recent level is the
    starting point. Returns predictions; scoring against the truth is the harness's job."""
    nd = bms.shape[0]
    rows, lab = [], []

    def wk_feats(a, b):
        return np.c_[
            (fec[b - 1] - fec[a]) / (b - 1 - a),
            soc[a:b].mean(0),
            temp[a:b].mean(0),
            bms[a:b].mean(0),
        ]

    for a in range(0, test_from_day - 6, 7):
        b = a + 7
        rows.append(wk_feats(a, b))
        lab.append((bms[b - 3 : b].mean(0) - bms[a : a + 3].mean(0)) / 4.0)  # %/day
    X, Y = np.vstack(rows), np.concatenate(lab)
    names = ["cycles per day", "mean charge held", "mean temperature", "health now"]
    m = lgb.LGBMRegressor(**LGB).fit(X, Y)
    a, b = nd - 7, nd
    rate_m = -m.predict(wk_feats(a, b))
    now = bms[-5:].mean(0)
    t = np.arange(nd)
    slope = np.polyfit(t, bms, 1)[0]
    level = bms.mean(0) + slope * (nd - 1 - t.mean())  # the fitted line today
    cap = 365.0 * 30  # beyond 30 years means "not in service life"
    days_m = np.clip((now - 80.0) / np.maximum(rate_m, 1e-6), 0, cap)
    days_b = np.clip((level - 80.0) / np.maximum(-slope, 1e-6), 0, cap)
    return {
        "days_model": days_m,
        "days_base": days_b,
        "rate_model": rate_m,
        "rate_base": -slope,
        "importance": _imp(names, m),
    }
