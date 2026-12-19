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
