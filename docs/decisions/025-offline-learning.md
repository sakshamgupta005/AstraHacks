# ADR 025 · Fixed-arrival charging replay

**Development and validation · Implemented and measured.** The learning branch stops at
Stage 3. Use the Session 9 Part 1 run interface and a recording baseline policy. Learn
the effect of delaying a plug request on a small neighbouring cluster. Keep the actual
driver and station counts fixed across inventory settings.

The teacher can see future swap deadlines. It must preserve the assigned packs and
charge at each visit and at the end. It may move starts later on a fixed charger order.
Compare wear on the same ledger for all schedules. The simulator's oracle exposes
aggregate charging and waiting increments for the cluster. Check its waiting time
before projecting those waits into the ledger.

Use one validation gate for the candidate across all paired worlds. Reject any
increase in failed visits or individual partial packs on any world. Among eligible
candidates compare mean relative wear, with baseline first and trees ahead of the
graph on ties. Preserve the initial decision and both results in the report.

**Proposed.** A live policy requires simulator support for branching a run. Fixed
arrivals cannot reveal how re-routing, queues and pack substitutions affect service.
