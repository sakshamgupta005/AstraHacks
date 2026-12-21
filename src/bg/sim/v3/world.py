"""World v3: WorldV2 with real station sites, real rush-hour traffic and transit corridors.

Selected by `world.version: v3` in config/sim.yaml (default v2). Changes vs v2, all set in
`config/cities/<city>.yaml` under `v3:`:
1. Stations: every site comes from the user-supplied Battery Smart list
   (data/external/stations/battery_smart_stations_clean.csv, scripts/build_v3.py). When the
   world needs fewer stations than the list has, the sites are picked greedily to cover the
   most corridor traffic within `station_reach_km` (the same intent as v2's "busiest cells",
   on real sites). When it needs more, the extra sites go to the transit stops with the most
   uncovered traffic ("filled"), never a grid. Chargers and packs per station stay as in v2
   (ASSUMPTION, N_min logic).
2. Traffic: driver speed and station travel time follow TomTom's time-of-day pattern
   (bg.sim.v3.traffic), e-rickshaws capped at `erickshaw_cap_kmh` (ASSUMPTION: 25 km/h).
3. Corridors start and end at real transit stops (bg.sim.v3.transit).
4. Station demand weight = the traffic of the corridors passing within `demand_reach_km` of
   it (shared equally when several stations are in reach; a corridor with none in reach
   goes to its nearest station), so the network total is unchanged.
"""

from __future__ import annotations

import csv
from datetime import timedelta
from typing import Any

import numpy as np

from bg.common.config import Params, project_root
from bg.sim.stations import StationsStatic, build_stations
from bg.sim.v2.city import city_cfg, km_between
from bg.sim.v2.world import ERICK, S, WorldV2
from bg.sim.v3.traffic import Traffic
from bg.sim.v3.transit import corridors_v3, transit_stops

CLEAN = "data/external/stations/battery_smart_stations_clean.csv"  # Delhi (tests)
TRAFFIC = "data/external/traffic/delhi_hourly_travel_time.csv"


class WorldV3(WorldV2):
    HOURLY_APPLY = True

    def __init__(self, city: str, sim_cfg: dict[str, Any], params: Params, *a, **k):
        seed = k.get("seed", a[3] if len(a) > 3 else None)
        self._v3_seed = int(seed if seed is not None else sim_cfg["seed"])
        self._v3_city = city
        v3 = city_cfg(city)["v3"]
        self.traffic = Traffic(project_root() / v3["traffic_csv"])  # public time-of-day pattern
        super().__init__(city, sim_cfg, params, *a, **k)

    # v2 sets self.cor from its random anchors-to-neighbourhood corridors; v3 replaces it
    @property
    def cor(self):
        return self._cor

    @cor.setter
    def cor(self, _v2_corridors) -> None:
        self._cor = corridors_v3(
            self._v3_city,
            self._v3_seed,
            S("trips.corridor_km_min"),
            S("trips.corridor_km_max"),
        )

    # ------------------------------------------------------------------ stations
    def _make_stations(self, n_stn: int, params: Params) -> StationsStatic:
        c = self.city
        v3 = c.cfg["v3"]
        bbox = {
            "lat_min": float(np.percentile(c.node_lat, 3)),
            "lat_max": float(np.percentile(c.node_lat, 97)),
            "lon_min": float(np.percentile(c.node_lon, 3)),
            "lon_max": float(np.percentile(c.node_lon, 97)),
        }
        st = build_stations(n_stn, bbox, self.rng, params)
        f = project_root() / v3["stations_csv"]
        if not f.exists():
            raise FileNotFoundError(f"{f} missing: run scripts/build_v3.py {self._v3_city}")
        with f.open(encoding="utf-8") as fh:
            rows = [r for r in csv.DictReader(fh) if r.get("role", "") != "competitor"]
        rlat = np.array([float(r["lat"]) for r in rows])
        rlon = np.array([float(r["lon"]) for r in rows])
        cor = self.cor
        owner = np.repeat(np.arange(cor.n), np.diff(cor.off))
        pw = cor.weight[owner] / np.diff(cor.off)[owner]  # traffic per corridor point
        reach = float(v3["station_reach_km"])

        def cover(lat, lon):  # (sites, points) within reach
            return np.stack(
                [km_between(a, b, cor.lat, cor.lon) <= reach for a, b in zip(lat, lon, strict=True)]
            )

        left = pw.copy()
        pick, kind = [], []
        cov = cover(rlat, rlon)
        for _ in range(min(n_stn, len(rows))):
            gain = cov @ left
            gain[pick] = -1.0
            i = int(np.argmax(gain))
            pick.append(i)
            kind.append("real")
            left[cov[i]] = 0.0
        lat, lon = list(rlat[pick]), list(rlon[pick])
        ids = [rows[i].get("station_id") or rows[i]["name"] for i in pick]
        labels = [f"list row {i + 1} ({rows[i].get('district', '')})" for i in pick]
        if n_stn > len(rows):  # fill at transit stops with the most uncovered traffic
            T = transit_stops(self._v3_city)
            fc = cover(T["lat"], T["lon"])
            for _ in range(n_stn - len(rows)):
                i = int(np.argmax(fc @ left))
                lat.append(float(T["lat"][i]))
                lon.append(float(T["lon"][i]))
                ids.append(f"filled:{T['name'][i]}")
                labels.append(f"filled at {T['name'][i]} ({T['kind'][i]} stop)")
                kind.append("filled")
                left[fc[i]] = 0.0
        st.lat, st.lon = np.asarray(lat), np.asarray(lon)
        self.v3_sites = {
            "id": ids,
            "label": labels,
            "kind": kind,
        }  # registered station list (observable)
        d2 = (st.lat[:, None] - st.lat[None, :]) ** 2 + (st.lon[:, None] - st.lon[None, :]) ** 2
        np.fill_diagonal(d2, np.inf)
        st.nearest_other = np.argmin(d2, axis=1).astype(np.int32)
        # demand: corridors passing within demand_reach_km, shared equally
        dr = float(v3["demand_reach_km"])
        dmin = np.full((n_stn, cor.n), np.inf)
        for s in range(n_stn):
            d = km_between(st.lat[s], st.lon[s], cor.lat, cor.lon)
            dmin[s] = np.minimum.reduceat(d, cor.off[:-1])
        near = dmin <= dr
        share = np.where(near.any(axis=0), near / np.maximum(near.sum(axis=0), 1), 0.0)
        lone = ~near.any(axis=0)
        share[dmin[:, lone].argmin(axis=0), np.flatnonzero(lone)] = 1.0
        w = share @ cor.weight + 0.02  # + 0.02 as in v2
        cap = v3.get("max_share_x")  # Session 11 Gurugram fix: no site above cap x average
        if cap:
            for _ in range(50):
                lim = float(cap) * w.mean()
                over = w > lim + 1e-9
                if not over.any():
                    break
                extra = (w[over] - lim).sum()
                w[over] = lim
                w[~over] += extra * w[~over] / w[~over].sum()
        st.demand_weight = w
        return st

    def _stock_demand(self, d, n_s: int) -> np.ndarray:
        """Session 11 fix: v3 stocks by its own corridor demand (the arrival share)."""
        w = np.asarray(self.stations.demand_weight, float)
        return w / w.sum() * float(d.packs.sum()) + 1.0

    # ------------------------------------------------------------------ traffic
    def _tf(self) -> float:
        return self.traffic.factor_utc(self.now, timedelta(hours=self.city.tz_h))

    def _apply_events(self) -> None:
        super()._apply_events()
        f = self._tf()
        d = self.drivers
        cap = float(self.city.cfg["v3"]["erickshaw_cap_kmh"])
        sf = self.speed_factor * f
        er = d.seg3 == ERICK
        lim = cap / np.maximum(d.avg_speed_kmh * self.day_mult, 1e-6)
        self.speed_factor = np.where(er, np.minimum(sf, lim), sf)

    def _travel(self, drv: int, s: int) -> tuple[float, float]:
        km, _ = super()._travel(drv, s)
        kmh = float(self.travel_kmh[drv]) * self._tf()
        if self.drivers.seg3[drv] == ERICK:
            kmh = min(kmh, float(self.city.cfg["v3"]["erickshaw_cap_kmh"]))
        return km, km / max(kmh, 1e-6) * 60.0 * self.ripple.travel_mult
