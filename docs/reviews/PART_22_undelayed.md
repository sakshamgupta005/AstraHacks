# Part 22 review of bcbe28a

**Hold merge for one remaining issue.** Locally, 45 tests passed including
the audit and hidden-truth suites. The delayed scenarios and inclusive cutoff
fixtures from the previous review pass. This is a synthetic code check only.

## Undelayed packs change the verdict

In src/bg/audit/replay.py:153 the delay check skips undelayed sessions. Those
same packs still contribute to scored_high at lines 275 and 359–365. A low
observation contradicting a high session end can therefore remove hours from
the denominator and improve the verdict.

Reproduce with tests/audit/test_replay.py's _log(). Copy its first charge as a
second pack called early, starting at START + 4 h and ending at START + 5 h.
Change the first handout's pack_id to early at hour 6. Append
_cover_samples("early", 5, 6, soc=100). The early session precedes the history
minimum, so it cannot be delayed. Keep the original charged pack intact.

| Synthetic early readings | Combined station | Early as only charge |
| --- | --- | --- |
| 100% | small saving | can't tell |
| 40% throughout, session still ends at 100% | clear saving | already lean |

The combined estimates are identical in the two rows. High hours change from
three to two, taking 15 minutes from below the cutoff to above it.

## Requested regression and fix

For every session ending at or above HIGH_SOC, reject an on-site low segment
covering the charge end (segment_start <= session.end < segment_end), even
with zero delay. Keep the existing full credited-interval check for both plans.
Withhold both estimates and return an explicit inconsistency reason. A later
drop after the credited interval remains valid.

I tried this additional condition in memory at the existing support check.
Both 40% examples then returned can't tell with null estimates. The valid
mixed case stayed small saving. All 36 audit tests passed with this probe.
Antigravity owns the source change. Recheck both cases, the threshold tests
and wall before merging. The independent honesty test remains pending.
