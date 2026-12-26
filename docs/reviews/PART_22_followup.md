# Part 22 follow-up on 588a8c6

**Return for fixes.** Audit and wall suites passed (36 tests). The original
tie and disjoint-pack cases now refuse. Independent honesty check pending.

## Fixture accepted

The 37:00–39:00 window supports a 15-minute delay over two hours (12.5%).
I checked 8,999 and 9,000 seconds of high-charge coverage (clear saving),
9,001 seconds and five hours (small saving). The 10% comparison is inclusive.

## Bug — unsupported savings despite contradictory charge measurements

In tests/audit/test_replay.py take _log() and set every sample for pack
"charged" to soc_pct=40. Leave end_soc_pct=100 at hour 37 and handout at 39.
Despite zero observed high-charge hours for this pack and a disagreement at
the exact charge end, audit returns small saving and both positive estimates
with no refusal reason. Reproduced locally on the unmodified commit.

src/bg/audit/replay.py lines 118–145 accept on-site coverage at any charge.
Lines 231–239 credit the full delay at the session's recorded final charge.
The classification at lines 341–349 can retain unsupported positive estimates.

Require high-charge evidence for the interval credited to each delayed high
charge. Withhold both estimates for contradictory readings at session end or
within the credited delay. Test low readings throughout, a mid-delay drop,
a mixed station with one inconsistent pack and a drop after the credited
interval. Keep the cutoff boundary tests. Resolve before the honesty check.
