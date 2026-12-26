# Part 2c review of aa373d0

**Open — warm-up duration.** All 20 local snapshots restored, handed over with
habits enabled, zero holdback disabled and learned nudges, and stepped 30 seconds
on aa373d0 and df70b9d. These checks used existing level-0 snapshots, which create
a fresh nudge engine at handover. They do not cover older active bookings.
The last smoothed failed counts exceed the provisional upper limits at both sizes
(38.05 vs 37.981 and 40.45 vs 37.644). Only six increments exist. Recheck the
registered seven-increment window on longer baselines before calling K settled.
The current warmup_k.py next() raises StopIteration on an unsettled final point.

**Bug — library resume.** scripts/warmup_library.py skips any existing pickle even
if its sidecar is missing or its driver/station settings differ. A failed child
also prints FAIL while the parent exits successfully. Require a matching pair and
propagate failures before relying on automatic resume. All current pairs exist.

**Not a bug — scope.** No simulator or Guardian source changed in the commit.
The counts are development diagnostics. The headline is still a draft.
The final commit contains both registration and results, so pre-run timing
cannot be verified from Git alone. No blind verdict was reviewed.

**Open — provenance.** Preserve the base commit and arm settings for screening.
Routing changes require separate evaluation. No wear or service claim follows
from a successful restore.
