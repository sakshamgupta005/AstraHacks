# ADR 018: Late-reservation handoff

Status: accepted (Session A). Guardian side: `NudgeEngine.late_check`, `running_late`
(`src/bg/learn/nudge.py`); world side: `WorldV2._handoff`, `_hold_longer`, booking `hold`
and `until` (`src/bg/sim/v2/world.py`). Values: `nudge.late_*` (params), `late.*` (sources).

- **Lateness in the world** comes from the plan-delay life event (ADR 020): a booked driver
  stopped mid-shift misses his window. Half of the late drivers tap "running late" with
  their own (noisy) ETA.
- **Detection** (Guardian, every 10 min, observable data only): the tap, or the vehicle
  stopped for 15 min (GPS still, charge not falling) within 45 min of the booked time.
  New arrival: from a tap, P50 = his ETA and P10 = 0.68 x the delay; from a stop,
  P50 = now + max(40 min - stopped so far, 10 min) + travel and P10 = now + travel + 5 min.
- **Rule:** his pair goes to the next customer only if a replacement pair can be full
  before his P10, counting packs already charging and waiting packs that fit on free
  chargers. The replacement is plugged in at once and held from P10 - 10 min (normal bookings: held from 45 min before; a readiness check 60 min before moves the booking to a nearby shop with packs, or plugs packs in and pushes the time, and tells him). Otherwise
  his pair stays held until his P50 + 30 min. The shop is told only "give this pack to the
  next customer; your regular is covered".
- **Broken reservation:** he arrives (on a booking, or within 3 h of a booking that ran
  out while he was late) and no full pair is ready. Target zero; reported per run.
