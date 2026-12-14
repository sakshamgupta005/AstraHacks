"""Evaluate a proof run (scripts/proof_run.py) against the hidden truth and answer key.

    python scripts/proof_eval.py data/proof/seed1042

Writes <dir>/results.json (all numbers) and <dir>/figdata.json (for make_figures.py).
The answer key and simulator ground truth are used ONLY here, to grade the ledger.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

from bg.common.config import load_params
from bg.ledger.attribution import FIXES, REASON_OWNER, REASONS
from bg.ledger.scores import ScoreParams, score_drivers, score_shops

R = {r: i for i, r in enumerate(REASONS)}
SHOP = [R["HOT_CHARGE"], R["HOT_SHELF"]]
DRIVER = [R["DEEP_DISCHARGE"], R["OVERLOAD"]]
MIN_DRIVER_KM = 50.0
RM_PER_ZONE = 4


def r2_identity(y, yhat) -> float:
    return float(1.0 - ((y - yhat) ** 2).sum() / ((y - y.mean()) ** 2).sum())


def prec_rec(flagged: np.ndarray, truth: np.ndarray) -> dict:
    tp = int((flagged & truth).sum())
    return {
        "k": int(flagged.sum()),
        "planted": int(truth.sum()),
        "true_pos": tp,
        "precision": round(tp / max(int(flagged.sum()), 1), 3),
        "recall": round(tp / max(int(truth.sum()), 1), 3),
    }


def bottom_k(score: np.ndarray, k: int) -> np.ndarray:
    """Flag the k highest scores (worst)."""
    f = np.zeros(score.shape[0], dtype=bool)
    f[np.argsort(-score, kind="stable")[:k]] = True
    return f


def main(d: Path) -> None:
    z = np.load(d / "accum.npz")
    key = json.loads((d / "answer_key.json").read_text())
    meta = json.loads((d / "meta.json").read_text())
    sp = ScoreParams.from_params(load_params())
    res: dict = {"run": meta}
    fig: dict = {"seed": meta["seed"], "days": meta["days"]}

    # ---------------------------------------------------------------- 1. accuracy
    est_b, tru_b = z["batt_total"], z["truth_by_bucket"]
    est, tru = est_b.sum(1), tru_b.sum(1)
    r = float(np.corrcoef(est, tru)[0, 1])
    slope = float(np.polyfit(tru, est, 1)[0])
    res["accuracy"] = {
        "per_battery_pearson_r": round(r, 4),
        "r_squared_linear": round(r * r, 4),
        "r_squared_vs_identity": round(r2_identity(tru, est), 4),
        "spearman_r": round(
            float(np.corrcoef(np.argsort(np.argsort(est)), np.argsort(np.argsort(tru)))[0, 1]), 4
        ),
        "mean_est_pct": float(est.mean()),
        "mean_truth_pct": float(tru.mean()),
        "est_over_truth": round(float(est.sum() / tru.sum()), 4),
        "fit_slope_est_on_truth": round(slope, 4),
        "by_bucket": {
            name: {
                "pearson_r": round(float(np.corrcoef(est_b[:, k], tru_b[:, k])[0, 1]), 4),
                "est_over_truth": round(float(est_b[:, k].sum() / tru_b[:, k].sum()), 4),
            }
            for k, name in enumerate(("road", "charger", "shelf"))
        },
    }
    rng = np.random.default_rng(0)
    pick = rng.choice(est.shape[0], min(4000, est.shape[0]), replace=False)
    edges = np.quantile(tru, np.linspace(0, 1, 21))
    which = np.clip(np.searchsorted(edges, tru, side="right") - 1, 0, 19)
    fig["calibration"] = {
        "truth": tru[pick].tolist(),
        "est": est[pick].tolist(),
        "bin_truth": [float(tru[which == i].mean()) for i in range(20)],
        "bin_est": [float(est[which == i].mean()) for i in range(20)],
        "r": r,
        "r2_identity": res["accuracy"]["r_squared_vs_identity"],
    }

    # ---------------------------------------------------------------- 4. wear split
    parts = z["batt_parts"].sum(0)
    unav = z["batt_unavoidable"].sum()
    total = est_b.sum()
    by_owner = {"driver": 0.0, "shop": 0.0, "policy": 0.0, "environment": float(unav)}
    for i in range(len(REASONS)):
        by_owner[REASON_OWNER[i]] += float(parts[i])
    days = meta["days"]
    n_b = est.shape[0]
    daily_fade = total / n_b / days
    res["wear_split"] = {
        "total_fade_pct_all_packs": float(total),
        "fleet_avg_daily_fade_pct_per_pack": float(daily_fade),
        "total_rupees": float(sp.rupees(total)),
        "by_bucket_share": {
            n: round(float(est_b[:, k].sum() / total), 4)
            for k, n in enumerate(("road", "charger", "shelf"))
        },
        "truth_by_bucket_share": {
            n: round(float(tru_b[:, k].sum() / tru_b.sum()), 4)
            for k, n in enumerate(("road", "charger", "shelf"))
        },
        "by_owner_share": {k: round(v / total, 4) for k, v in by_owner.items()},
        "by_owner_rupees": {k: round(float(sp.rupees(v)), 0) for k, v in by_owner.items()},
        "by_owner_days_of_life_per_pack": {
            k: round(v / n_b / daily_fade, 3) for k, v in by_owner.items()
        },
        "by_reason_share": {rc: round(float(parts[i] / total), 4) for i, rc in enumerate(REASONS)},
        "avoidable_share": round(float(parts.sum() / total), 4),
    }
    fig["split"] = {
        "bucket": res["wear_split"]["by_bucket_share"],
        "truth_bucket": res["wear_split"]["truth_by_bucket_share"],
        "owner": res["wear_split"]["by_owner_share"],
        "reason": res["wear_split"]["by_reason_share"],
    }

    # ---------------------------------------------------------------- 2. drivers
    drv_ids = list(z["drv_ids"])
    bad_d = np.isin(np.array(drv_ids), key["bad_drivers"])
    km, n_w = z["drv_km"], z["drv_km"].shape[1]
    rows = km > 0
    di, wi = np.nonzero(rows)
    kmr = km[rows]
    ds = score_drivers(
        kmr,
        z["drv_avoid"][rows],
        z["drv_road_wear"][rows],
        z["drv_segment"][di],
        wi,
        z["drv_amb_km"][rows] / kmr,
        z["drv_soh_km"][rows] / kmr,
        sp,
    )
    n_d = km.shape[0]

    def per_driver(v: np.ndarray) -> np.ndarray:
        num, den = np.zeros(n_d), np.zeros(n_d)
        np.add.at(num, di, v * kmr)
        np.add.at(den, di, kmr)
        return num / np.maximum(den, 1e-9)

    tot_km = km.sum(1)
    elig = tot_km >= MIN_DRIVER_KM
    norm = per_driver(ds.ratio)[elig]
    raw = per_driver(ds.ratio_raw)[elig]
    bad = bad_d[elig]
    k = int(bad.sum())
    f_norm, f_raw = bottom_k(norm, k), bottom_k(raw, k)
    res["detection_drivers"] = {
        "eligible_drivers": int(elig.sum()),
        "min_km": MIN_DRIVER_KM,
        "normalised_at_k_planted": prec_rec(f_norm, bad),
        "raw_at_k_planted": prec_rec(f_raw, bad),
        "normalised_recall_at_2k": prec_rec(bottom_k(norm, 2 * k), bad)["recall"],
    }

    # ---------------------------------------------------------------- 3. fairness
    thr, load = z["drv_threshold_soc"][elig], z["drv_load_factor"][elig]
    good = ~bad & (thr >= 20) & (load <= 1.1)  # well-behaved (eval-only ground truth)
    normal = ~bad
    amb = per_driver(z["drv_amb_km"][rows] / kmr)[elig]
    soh = per_driver(z["drv_soh_km"][rows] / kmr)[elig]
    seg = z["drv_segment"][elig]
    hot = amb >= np.quantile(amb[normal], 2 / 3)
    old = soh <= np.quantile(soh[normal], 1 / 3)
    wk_amb = np.zeros(n_w)
    for w in range(n_w):
        m = wi == w
        wk_amb[w] = float((z["drv_amb_km"][rows][m]).sum() / kmr[m].sum())

    def fpr(flag: np.ndarray, group: np.ndarray) -> dict:
        n = int(group.sum())
        return {
            "n": n,
            "flagged": int((flag & group).sum()),
            "fpr": round(float((flag & group).sum() / max(n, 1)), 4),
        }

    groups = {
        "well_behaved_all": good,
        "well_behaved_hot_tercile": good & hot,
        "well_behaved_older_packs_tercile": good & old,
        "well_behaved_e_rickshaw": good & (seg == 0),
        "well_behaved_delivery_2w": good & (seg == 1),
        "not_planted_all": normal,
        "not_planted_hot_tercile": normal & hot,
        "not_planted_cooler_two_thirds": normal & ~hot,
        "not_planted_older_packs_tercile": normal & old,
        "not_planted_e_rickshaw": normal & (seg == 0),
        "not_planted_delivery_2w": normal & (seg == 1),
    }
    res["fairness"] = {
        "definition": "flagged = in the worst k drivers, k = number planted; well-behaved = "
        "not planted, swap threshold >= 20 % and load factor <= 1.1 (simulator ground truth, "
        "used only for grading)",
        "weekly_mean_ambient_while_driving_c": [round(float(x), 2) for x in wk_amb],
        "with_referee": {g: fpr(f_norm, m) for g, m in groups.items()},
        "without_referee": {g: fpr(f_raw, m) for g, m in groups.items()},
        "flag_sets_overlap": int((f_norm & f_raw).sum()),
    }

    # ---------------------------------------------------------------- coins economics
    drv_avoid_rs = float(sp.rupees(z["drv_avoid"].sum()))
    res["coins"] = {
        "total_coin_rupees": round(float(ds.coin_rupees.sum()), 0),
        "total_driver_avoidable_rupees": round(drv_avoid_rs, 0),
        "wear_saved_vs_peer_median_rupees_by_better_than_median": round(
            float(ds.saved_rupees[ds.saved_rupees > 0].sum()), 0
        ),
        "coin_rupees_per_driver_day": round(
            float(ds.coin_rupees.sum()) / max(int(elig.sum()), 1) / days, 2
        ),
        "planted_bad_coin_rupees_per_driver_day": round(
            float(ds.coin_rupees[bad_d[di]].sum()) / max(int(bad_d.sum()), 1) / days, 2
        ),
        "normal_coin_rupees_per_driver_day": round(
            float(ds.coin_rupees[~bad_d[di]].sum()) / max(int((~bad_d).sum()), 1) / days, 2
        ),
    }

    # ---------------------------------------------------------------- 2. shops + RM list
    stn_ids = list(z["stn_ids"])
    zones = list(z["zones"])
    bad_s = np.isin(np.array(stn_ids), key["bad_stations"])
    sparts, swaps = z["stn_parts"], z["stn_swaps"]
    n_s = swaps.shape[0]
    si, wi_s = np.nonzero(swaps > 0)
    shop_av = sparts[:, :, SHOP].sum(2)
    ss = score_shops(shop_av[si, wi_s], swaps[si, wi_s], z["stn_zone"][si], wi_s, sp)
    num, den = np.zeros(n_s), np.zeros(n_s)
    np.add.at(num, si, ss.ratio * swaps[si, wi_s])
    np.add.at(den, si, swaps[si, wi_s])
    ratio_s = num / np.maximum(den, 1)
    ks = int(bad_s.sum())
    f_s = bottom_k(ratio_s, ks)
    care = np.zeros(n_s)
    np.add.at(care, si, ss.care * swaps[si, wi_s])
    care /= np.maximum(den, 1)

    sw_tot = swaps.sum(1)
    av_all = sparts.sum(1)  # (n_s, reasons) over the whole run
    shop_rs_per_swap = sp.rupees(av_all[:, SHOP].sum(1)) / np.maximum(sw_tot, 1)
    all_rs_per_swap = sp.rupees(av_all.sum(1)) / np.maximum(sw_tot, 1)
    rm = []
    for zi in range(len(zones)):
        m = np.nonzero(z["stn_zone"] == zi)[0]
        top = m[np.argsort(-shop_rs_per_swap[m])[:RM_PER_ZONE]]
        rm.extend(int(t) for t in top)
    glob20 = np.argsort(-shop_rs_per_swap)[:20]

    def station_card(s: int) -> dict:
        shop = av_all[s, SHOP]
        tot = av_all[s].sum()
        reasons = sorted(
            ((REASONS[i], float(av_all[s, i])) for i in range(len(REASONS))),
            key=lambda x: -x[1],
        )[:2]
        return {
            "station_id": stn_ids[s],
            "zone": zones[int(z["stn_zone"][s])],
            "swaps": int(sw_tot[s]),
            "shop_avoidable_rupees_per_swap": round(float(shop_rs_per_swap[s]), 2),
            "all_avoidable_rupees_per_swap": round(float(all_rs_per_swap[s]), 2),
            "care_score": round(float(care[s]), 3),
            "top_reasons": [
                f"{rc}: {v / max(tot, 1e-12):.0%} of avoidable wear — {FIXES[rc]}"
                for rc, v in reasons
            ],
            "planted_bad": bool(bad_s[s]),
            "shop_share_of_its_avoidable": round(float(shop.sum() / max(tot, 1e-12)), 3),
        }

    res["detection_shops"] = {
        "stations": n_s,
        "at_k_planted": prec_rec(f_s, bad_s),
        "rm_list_top_per_zone": RM_PER_ZONE,
        "rm_list_size": len(rm),
        "planted_in_rm_list": int(bad_s[rm].sum()),
        "planted_in_global_top20": int(bad_s[glob20].sum()),
        "planted_total": int(bad_s.sum()),
        "care_score_planted_mean": round(float(care[bad_s].mean()), 3),
        "care_score_others_mean": round(float(care[~bad_s].mean()), 3),
        "median_shop_care_score": round(float(np.median(care)), 3),
        "share_of_shops_with_zero_care": round(float((care == 0).mean()), 3),
        "bonus_rupees_total": round(float(ss.bonus_rupees.sum()), 0),
    }
    res["rm_visit_list"] = [station_card(s) for s in rm]
    res["station_leaderboard_worst10"] = [
        station_card(int(s)) for s in np.argsort(-all_rs_per_swap)[:10]
    ]
    fig["shops"] = {
        "shop_rs_per_swap": shop_rs_per_swap.tolist(),
        "planted": bad_s.tolist(),
    }
    fig["drivers"] = {"ratio": norm.tolist(), "planted": bad.tolist()}

    # ---------------------------------------------------------------- 5. opening hours
    prm = load_params()
    o, c = int(prm("stations.open_hour_local")), int(prm("stations.close_hour_local"))
    night = np.array([(h < o) or (h >= c) for h in range(24)])
    tb, lb, lp = z["truth_hour_bucket"], z["led_hour_bucket"], z["led_hour_parts"]
    tsf = z["truth_hour_shelf_full"]
    res["overnight"] = {
        "closed_hours_local": f"{c:02d}:00-{o:02d}:00",
        "truth_shelf_wear_total_pct": float(tb[:, 2].sum()),
        "truth_shelf_wear_overnight_pct": float(tb[night, 2].sum()),
        "truth_overnight_share_of_shelf": float(tb[night, 2].sum() / tb[:, 2].sum()),
        "truth_overnight_shelf_at_full_soc_pct": float(tsf[night].sum()),
        "truth_overnight_share_of_all_wear": float(tb[night].sum() / tb.sum()),
        "ledger_shelf_wear_overnight_pct": float(lb[night, 2].sum()),
        "ledger_overnight_share_of_shelf": float(lb[night, 2].sum() / lb[:, 2].sum()),
        "ledger_overnight_full_dwell_pct": float(lp[night, R["FULL_DWELL"]].sum()),
        "ledger_overnight_hot_shelf_pct": float(lp[night, R["HOT_SHELF"]].sum()),
        "truth_wear_total_pct": float(tb.sum()),
        "ledger_wear_total_pct": float(lb.sum()),
    }

    (d / "results.json").write_text(json.dumps(res, indent=1))
    (d / "figdata.json").write_text(json.dumps(fig))
    print(
        json.dumps(
            {k: res[k] for k in res if k not in ("rm_visit_list", "station_leaderboard_worst10")},
            indent=1,
        )
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
