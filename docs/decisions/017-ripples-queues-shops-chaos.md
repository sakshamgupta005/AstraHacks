# ADR 017: Ripples - queues, shops that react, chaos days, ripple trace

Status: accepted (Session 8, part 2). Simulator realism, hidden from Guardian, applies to
every policy. All values are assumptions in `config/sources.yaml` (`queue.*`,
`shop_react.*`, `chaos.*`, `booking.*`). Code: `src/bg/sim/v2/ripples.py`.

- **Queues:** 1 staff per station (2 where the station has more chargers than the median);
  a visit takes 2.5 min (+1 per extra pack). (Session A: now 2.0 min mean, sourced from
  Battery Smart's "under two minutes", lognormal with CV 0.5. From Session A, the main case
  is shops following the plan exactly, `scheduler.full_compliance` = 1; the reactive
  compliance below is the second case.) A driver whose wait would exceed his own
  tolerance (median 10 min, lognormal) leaves for the next shop on his list; booked drivers
  go first. Waits are recorded in minutes (they replace travel minutes as the stand-in).
- **Shops react:** a shop follows Guardian's "wait" advice with its own compliance: for
  each returned pack it decides once, and with probability 1 - compliance plugs it in at
  once. (A first version redrew every hour; that compounding plugged most waiting packs
  within a few hours and halved the wear cut, which is not what "compliance" means.) Compliance falls 0.05 a
  day when the shop loses traffic (< 85 % of its 7-day mean) while a neighbour within 2 km
  gains; it recovers 0.02 a day on balanced days. A shop next to a busy, always-full (or
  hoarding) neighbour starts hoarding (plugs everything) with chance 0.2 a day and stops
  with chance 0.1 per balanced day. Shop points are not wired into compliance yet.
- **Driver ripples:** a stranding or a broken promise lowers trust in that shop and spreads
  by word of mouth along the corridor; trust feeds the next station choice.
- **Chaos days:** on about 1 day in 3, one event (two with chance 0.3): an unannounced
  closure (3-8 h), a power cut (chargers off 1-3 h), rain (25 % more trips, 40 % slower to
  reach a station, 3-6 h) or a local demand spike (60 % more trips within 2 km, 2-4 h).
  Own random stream, so every policy sees the same events.
- **Ripple trace:** hop 1 = the station shut or cut, the drivers inside a spike, or drivers
  hurt during rain; hop n+1 = a driver hurt (shut, no pack, partial, queue > 5 min, left
  the queue) at a hop-n station, a station a hop-n driver was diverted to or drained, a shop
  that lost traffic to or copied a hop-n neighbour. Up to hop 4. Each step is logged in the
  story log as `ripple` (cascade id, hop, via station) for the demo's chain of dots.
