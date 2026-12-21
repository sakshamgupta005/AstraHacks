# Read-only station audit

The audit reads a JSON export of observed station events and writes a report to stdout.
Run it with `uv run python -m scripts.audit_station --enable-audit LOG.json`. The
`--schema` option prints the JSON Schema. `--synthetic-example` replays the fixture in the
CLI. Every mode requires `--enable-audit`.

## Input and calculation

One record covers one station and a declared observation window. Provide timezone-aware
pack readings, observed ready-stock counts, charger sessions, and one handout row per pack.
Pack readings include whether the pack is on site. Charge sessions include start and end
times, charge percentages, observed temperature, and pack age. Hours at or above 90% are
integrated over observed on-site sample intervals and split at UTC midnight.

The conservative and central alternatives request fixed short delays at observed charge
starts. Each decision uses previous handouts, currently observed full stock and available
chargers. Prior shifted orders count against the available buffer. Later events check the
proposed schedules for missed handouts and charger conflicts. An inconsistent schedule
refuses the estimate for the affected station. Calendar wear uses the difference between
station time at the observed starting and ending SoC, at the recorded temperature and age.

The project ledger implements Schimpe et al.'s calendar ageing model. The audit follows
BLAST-Lite's use-profile approach by keeping timestamps, temperature and SoC together and
labelling estimates as modeled. [Schimpe et al.](https://doi.org/10.1149/2.1181714jes) · [BLAST-Lite](https://github.com/NatLabRockies/BLAST-Lite)

## Reading the report

| Bucket | Meaning |
|---|---|
| clear saving | The conservative plan finds a positive modeled saving and substantial high-charge dwell reduction. |
| small saving | A complete, feasible replay finds a smaller opportunity. |
| already lean | The complete observation window shows no eligible opportunity for the proposed policy. |
| can't tell | The inputs or the proposed replay are insufficient to estimate reliably. Reasons explain which condition failed. |

Refusal reasons cover short observation windows, missing charger session times, gaps in
recording, material changes in demand, and proposed schedules that cannot serve the recorded
handouts. The initial thresholds are three days of coverage, a maximum 30-minute observed
clock gap, and at most a 50% change in handout count from the first half of the window to
the second. A clear saving requires the conservative replay to reduce at least 10% of the
observed high-charge dwell. These are audit assumptions. The paired honesty check is pending
on recorded simulator logs.

`bg.audit.honesty.check_honesty` expects ten distinct run IDs and, for every run, the
conservative, central and measured paired savings in the same units. At least nine
conservative estimates must be at or below measured saving. The central mean must be within
30% of the measured mean. `check_damaged_log_refusals` checks explicit refusals on the fixed
set of damaged-log examples supplied by the evaluator.

## Synthetic report excerpt

The bundled example contains one pack that charges and is handed out on the same schedule
each day. The audit emits the following excerpt alongside the SoH estimates and coverage.

```json
{
  "station_id": "synthetic",
  "example_pack_hours": {
    "2027-02-01": 4.0,
    "2027-02-02": 4.0,
    "2027-02-03": 4.0,
    "2027-02-04": 4.0
  },
  "bucket": "small saving",
  "reasons": []
}
```
