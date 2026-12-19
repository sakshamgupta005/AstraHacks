# ADR 019: Incentives

Status: accepted (Session A). Values: `coins.shop_points_plan`, `incent.*` (sources),
`nudge.taper_*`, `scheduler.field_ratio` (params).

- **Shops:** points stay small (20 a shop-day at full plan compliance, INR 1 a point) and
  are paid only for following the charging plan. No per-redirect notice. The fairness check
  compares each shop's swap income (INR 55 a swap, the partner share) with the same
  seed's baseline: points must at least offset any income a shop loses.
- **Drivers:** the main zero-cost reward is a pair held at rush hour. Booking coins taper
  by 25 % per kept booking (floor 25 %); in the world a driver who has kept 3 bookings
  values the held pair at INR 8 by itself. Coin cost per driver is reported by week.
- **Field-team call:** a station charging more than 2x its forecast need over one charge
  time is flagged on the dashboard (no money).
