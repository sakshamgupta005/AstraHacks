# ADR 026 · Paired station charging experiments

**Development and validation · Proposed decision rule for Task 02.** Use Delhi v2,
8,000 packs, 1,852 drivers and all 44 stations. Use a five-minute tick and 48 hours
for each arm. Keep every validation seed from 50000 through 50019 in the comparison.
Fit only on development seeds 100–105. See [the report](../learn_report_02.md).

Predict charge starts in the next ten minutes. Share the level 4 planner's forecast,
safety valve, warm-up and full nudges with every learned arm. Check that LightGBM
can reproduce level 4 within three percentage points of whole-run corrected wear
before fitting either hindsight model. The hindsight teacher may use future
baseline swap counts. Keep that tape out of learned inputs. Score every simulation
with the same Part 1 correction and report raw sensitivity too.

The acceptance log at c3c0a5f contains earlier tolerances but no paired confidence
formula. Use one-sided 95% Student t upper limits on policy minus baseline over
paired seeds. Require nonpositive bounds on failed visits, partial packs and partial
packs per thousand handouts. Require at least two percentage points more mean wear
reduction than level 4. Report regressions per seed separately. Use the unlocked
trees as the first candidate and report both architectures with both settings.
Do not promote a model based on action agreement. No blind tests.
