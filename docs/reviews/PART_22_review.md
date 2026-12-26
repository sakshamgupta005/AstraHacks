# Part 22 audit review of 71a7e2c

**Return for fixes before the honesty test.** Reproduced on the existing synthetic
fixture in tests/audit/test_replay.py with load_params(). These are development
checks only. No station data or simulator seeds were used.

## Bug 1. Tied readings change the verdict

In _log(), duplicate samples[0] at the same instant with soc_pct=10.
Insert the copy at index 0 and the verdict is clear saving. Insert it at index 1
and the verdict is small saving. The last reading silently wins in _pack_hours.
For ready[143], duplicate the row with packs=0 and insert at 143 versus 144.
The first case gives clear saving, the second can't tell. _plan picks the last
tied reading before the decision. Equivalent timestamps should compare in UTC.

Regression requirement for both orders and both record types: conflicting values
must produce an explicit refusal with both estimates withheld. Identical copies
should leave the report unchanged. Check pack samples by pack ID and instant,
ready counts by instant. Handle conflicting on_site flags as well.

## Bug 2. Unrelated telemetry qualifies unobserved packs

The unmodified fixture has 45 minutes of observations for pack 'observed'
and its only charge belongs to 'charged'. It passes as clear saving.
Removing all readings produces can't tell. Changing 'observed' to another
unrelated ID restores clear saving. The global nonempty check in audit() allows
a single unrelated interval to qualify all charges, and clear saving compares
delayed hours against a different set of packs.

Require telemetry coverage for each scored pack over the relevant high-charge
interval, with a refusal when evidence is missing. Use the same pack population
and time window for delayed and observed hours. Update the positive fixture to
show the charged pack through the delay window. Retain a disjoint-pack negative
test and a mixed covered/uncovered station test.

## Open

Re-run the wall and audit tests after fixes. The registered honesty comparison
and independent field validation remain pending.
