# ADR 016: Reserve dial and habit nudges (bookings, standing slots)

Status: accepted (Session 8, part 2). Guardian side; reads only what ADR 013 allows.

**Reserve dial.** `scheduler.cover_quantile` sets the demand quantile the shelf holds (it
replaces the fixed P90 in the cover, the JIT need and the never-worse valve). With it the
frontier sweeps 15 levels (scripts/frontier.py): level 1 = ADR 012 (P90 + 1 pair, morning
floor, 2 spare packs); then the margin goes, the quantile falls in 5-point steps to P50 and
in 10-point steps to P10; the morning floor and spare packs drop out on the way.

**Booked swap.** One to three hours before a driver's expected swap (T1 live arrival),
Guardian may offer: "next swap at shop X on your route around HH:MM, pair reserved, +N
coins". X is chosen on-route first (on his GPS heading), with packs forecast ready then
(the promise, net of other bookings) and lower recent traffic (load balancing). Coins are
paid only when he turns up; a no-show releases the pair after 20 minutes and lowers his
observed reliability (Beta(4, 1) prior).

**Standing slot.** After 3 kept bookings within an hour of each other at the same shop,
Guardian offers a standing daily slot. Each morning the driver confirms (or skips) today's
slot; coins per slot swap are full in week 1, half in week 2, then none (priority only: a
reserved pair, no queue). Habit strength = share of his swaps inside the slot.

**Planner link.** Confirmed bookings and slots, weighted by observed reliability, are fed to
the planner as near-certain demand (`firm`): counted without the forecast spread and taken
out of the P50 stream, so the cover keeps less for them.

All B3 guardrails apply (offer cap, reserve, anti-farming, budget). Booking value per kept
swap is an assumption (`nudge.value_booking_rupees`), checked against the simulated wear
saving in the frontier.
