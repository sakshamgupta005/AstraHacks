# ADR 021: Weighted routing

Status: accepted (Session A). Guardian side: `NudgeEngine._route`. Weights: `nudge.route_*`
(params), all assumptions.

Redirects, look-aheads, bookings (and so standing slots) go to the eligible shop with the
lowest total cost in INR, not the nearest:
detour minutes x INR 2/min (plus its coin cost) + expected queue (M/D/1 from the last
hour's visits, 2 min handover) x INR 2/min + INR 5 per bad experience Guardian has seen for
this driver at that shop + INR 10 per pack the shop is forecast short at his arrival
- INR 2 per spare full pack (capped at 3; the same as a cost when short) + 3 min if the shop
is behind him (bookings). Reported: share of decisions where the chosen shop is not the
nearest eligible one.

## Redirect eligibility and traffic

Immediate and look-ahead redirects check every candidate against the driver's observed
charge and the existing on-road reserve before ranking shops. A candidate that would
leave the driver below reserve is ineligible. An immediate redirect also checks that
the shop's posted hours cover the estimated arrival from the driver's current position.

Routing costs and detour prices use World v3's public time-of-day speed factor when
available. World v2 uses the configured speeds. These estimates use GPS and the existing
circuity assumption. The look-ahead stock check still uses the forecast for the driver's
expected swap time.

For immediate redirects, the nudge engine counts full shelf packs available at the
time of the offer. It subtracts packs currently held for other drivers at the original
shop and at each alternative. The count comes from Guardian's confirmed bookings and
standing slots. It follows ADR 018's hold start, rebooking, handoff, and release rules.
An alternative needs enough available packs for the driver plus the existing spare.
