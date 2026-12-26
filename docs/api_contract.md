# Frontend contract for recorded comparisons and live stations

Part 25, developer handoff. Use the recorded endpoints to show a matched
baseline and Guardian comparison. Live station queries use the current database
clock and have no playback time selector. Label the two views separately.
All JSON fragments below are synthetic shape examples with fields omitted.
Only the [claims register](claims.md) can supply public performance figures.

## Replay a closure with the existing API

The [playback router](../src/bg/api/v1/demo.py) reads local recordings. An
independent viewer can use explore mode without changing the shared director.
The service chooses the configured recording and can fall back to mini. Read
the returned recording name before showing a scenario title.

1. Fetch **GET /v1/demo/meta** once on opening the replay. Keep the station
   order for the lifetime of this recording. Invalidate cached frames if it changes.

       {"recording":"example","days":3,"stations":[{"id":"A","lat":28.6,"lon":77.2}],
        "closure":{"station_id":"A","neighbour_id":"B","day":2}}

2. Fetch **GET /v1/demo/frame?mode=explore&day=2&t=08:00**. Use local HH:MM
   and a day from 1 through meta.days. The server selects the first recorded
   time at or after the requested time, clamping to the last frame. Use the
   returned timestamp for the scrubber. Frame indices start at zero.

       {"mode":"explore","day":2,"date":"2027-02-02","t":"08:00","frame":96,
        "stations":{"baseline":[[2,5,0]],"guardian":[[3,5,0]]},
        "counters":{"baseline":{"stranded":2},"guardian":{"stranded":1},"delta":{"stranded":1}}}

   Map each station by its original metadata index before sorting or filtering.
   Each tuple is [ready packs at full charge, stock, closed flag]. A closed flag
   of 1 means closed. The stock field includes packs below full. Use the full
   count to indicate availability. The delta sign is baseline minus Guardian.
   Positive means fewer stranded drivers for Guardian and fewer completed swaps
   for Guardian when the metric is swaps. Display the metric's direction explicitly.
   wait_min includes simulated offer wait and closure detours. It is a total.

3. Fetch **GET /v1/demo/days** for day totals. The optional guardian_no_notify
   series isolates a replay with notifications disabled. Only draw it when present.

       {"guardian":[{"day":1,"cumulative":{"packs_full":7},"this_day":{"packs_full":7}}]}

   packs_full is the end-of-day stock level. Other daily counters are differences
   from the previous cumulative reading. Use the recording's day index on both sides.

4. Fetch **GET /v1/demo/learning?station=A** when the user opens a shop.
   URL-encode the ID obtained from meta. A missing station error is HTTP 404.

       {"station_id":"A","mae_by_day":[{"day":1,"date":"2027-01-31","station_mae":null,"fleet_mae":null}],
        "hourly_last_day":[{"hour":8,"forecast_p50":3,"actual":4}]}

   Show gaps for null errors. Warm-up dates precede playback. For a guided tour,
   GET /v1/demo/frame?mode=director&day=1 returns callout, step, steps and metrics.
   The director cursor is shared by the process. Use explore for independent sessions.

## Inspect current stations

The [application](../src/bg/api/main.py) requires a company X-API-Key for
these routes. Keep the key on the trusted backend. Responses with 401 require a
valid session and 403 indicates insufficient scope. Use FastAPI's detail message
for errors. The backed services require a populated environment.

| Request | Example response fragment | UI behaviour |
| --- | --- | --- |
| GET /v1/company/stations?limit=50&offset=0&days=7 | {"items":[],"total":0,"limit":50,"offset":0,"next_offset":null} | Pass zone when filtering. Follow next_offset until null. The period is a historical wear window. |
| GET /v1/stations/A/shelf | {"station_id":"A","count":1,"by_state":{"ON_SHELF":1},"packs":[{"battery_id":"P","soc_pct":87,"state":"ON_SHELF","temp_c":null,"ts":null}]} | An empty registered shop returns an empty list. Unknown station returns 404. Show missing temperature as unknown. |
| GET /v1/forecast/stations/A?horizon_h=4 | {"station_id":"A","from":"2027-02-02T08:00:00+05:30","horizon_h":4,"swaps_p50":3,"swaps_p90":5} | Use a positive horizon up to 24 hours. The signal fields break out habit, live activity and yesterday's count. |
| GET /v1/stations/A/plan | {"station_id":"A","mode":"fallback","reason":"example","summary":{"PLUG_IN":1},"packs":[{"battery_id":"P","action":"PLUG_IN","reason":"example","at":"2027-02-02T08:00:00+05:30"}]} | Show the plan reason, then the relevant pack reason. HTTP 409 means swap history is unavailable. |

The [action builder](../src/bg/scheduler/actions.py) uses HAND_OUT for a ready
pack, KEEP_CHARGING for a pack already charging, PLUG_IN for a scheduled start
and HOLD for a resting pack. The action time for HOLD is null. A plan also
returns need_by_hour, supply_by_hour and hours_local. Check the timestamp
before combining shelf and plan responses.

## Remaining integration work

- **Recording selection.** Playback currently loads the server-selected recording.
  An explicit run selector would let the teammate switch stress runs safely.
- **Map hierarchy.** Playback provides all sites together. The company list supports
  zone filters and pagination. City, district, cluster and map-bounds loading still
  need a shared hierarchy and an endpoint that queries it.
- **Station comparison.** A frame gives stock on both sides. Historical per-pack
  decisions, stable reason codes and ranked influences need a recorded decision
  stream keyed by recording, side, station and frame. Keep these fields unavailable
  on older recordings. A current plan could show the wrong reason for a past action.

## Verification

Run the offline playback checks with
`uv run pytest -q tests/test_demo.py -k "playback_works_offline or loop"`.
Inspect the [recording writer](../src/bg/demo/record.py) for station tuple order.
The [company](../src/bg/api/v1/company.py), [shelf](../src/bg/api/routes/stations.py)
and [planning](../src/bg/api/routes/planning.py) schemas above were checked in
source. Live data and credentials still need an integration check.
