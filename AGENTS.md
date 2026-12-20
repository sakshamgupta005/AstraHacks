# AGENTS.md: standing rules for this project (Codex)

Copied from `CLAUDE.md` (the source of truth; if they differ, `CLAUDE.md` wins), plus the
"Codex boundaries" section at the end.

These hold in every session. Read `docs/progress.md` (where the project stands),
`docs/readiness.md` (what is ready to show) and `docs/next_session.md` (the current brief)
before starting work.

## How to work
- One Claude Code session at a time on this repo. Never run two sessions that write here.
- Talk little: no narration between tool calls, just a short summary at the end.
- Smallest change that solves the task; don't re-read the whole codebase.
- Tooling: `uv run` for everything; `uv run ruff format` + `uv run ruff check` and
  `uv run pytest` must pass before any commit.

## Run policy
- Dev runs: 2k packs x 2 days. Measurement runs: 5k packs (frontier: 21 days, 10 workers).
- Headline (long or large) runs only when the user asks, or as an end-of-day batch.
- Announce any run expected to take more than 5 minutes, with the expected time.
- Keep the machine awake during long batches (a sleep cost 18 h in Session A).

## Seed rules
- Tune only on seeds 43-52 (5k x 21 d frontier). Seed 48 is the stress world (ADR 023,
  Tukey fence fixed from baselines before any Guardian result).
- Blind tests run on never-used seeds, and the seeds are registered in
  `docs/acceptance_log.md` BEFORE the run. A seed used once is spent for blind tests.
- Every attempt is logged in `docs/acceptance_log.md`: failed ones and changed rules
  included, with the reason. Rules (pass criteria, checks) are fixed before results; if a
  rule turns out to be wrong, the fix and why are logged before it is used.

## Hidden-truth wall
- Guardian (everything outside `src/bg/sim/`) reads only swap records, telemetry, offers,
  driver reports and the registered station list. Never the world's hidden attributes.
- Every new hidden world attribute goes into `HIDDEN` in `src/bg/sim/v2/guard.py` and
  `HIDDEN_ATTRS` in `tests/test_hidden_truth.py`; the wall test must pass.

## Bots and data
- Drivers, shops and all bots are plain Python rules. No AI, no LLM, no API keys.
- No scraping.
- Every assumption is labelled in `config/sources.yaml`: either `assumption: true`, or a
  `source_url` plus `note`. Every source URL is also listed in
  `config/verified_sources.txt` (a test enforces it). `config/params.yaml` (Guardian side)
  sources start with "assumption".
- Decisions get an ADR in `docs/decisions/`.

## Claims (`docs/claims.md`)
- Only numbers in `docs/claims.md` may be said publicly (pitch, demo, README). Each claim
  cites its runs, seeds, config commit, world (fleet ratio, compliance mode) and whether it
  is blind or development. Never combine numbers from different configs or experiments.
- Money claims in INR with low/mid/high assumptions, alongside the share of the ceiling.
  Wear claims use the terminal-corrected number; quote whole-run share of ceiling only.
- A claim whose evidence changes is updated or struck in the same session.
- (Reworded in Session 9 from the user's Part 0 decision.)

## Every session
- Update `docs/readiness.md` (what is ready, what is not, what blocks it).
- Update `docs/progress.md` so its last section says exactly where the project stands.
- Commit at the end of a session (only when the user asks to push).

## Codex boundaries
- Work only on branches named `codex/*`. Never commit to `main`.
- Put new code only in `src/bg/learn/`, `scripts/learn/` and `tests/learn/`.
- Don't edit `src/bg/sim/`, `config/params.yaml`, `docs/acceptance_log.md` or
  `docs/claims.md`. List any simulator change you need as a request in your report.
- Seed blocks (ADR 025): training 100-999, validation 50000-50099, sealed test
  60000-69999 (branch `codex/learning`). 43-52 and 400000+ belong to Claude Code. Never use
  any seed already named in `docs/acceptance_log.md`.
- Every model input must pass the hidden-truth wall test (`tests/test_hidden_truth.py`).
  It scans `src/bg/` (outside `sim/`) and `scripts/learn/`; point it at any other new
  module or folder with `BG_WALL_PATHS="path/a.py:path/dir" uv run pytest tests/test_hidden_truth.py`
  (os.pathsep-separated). If a new module needs Guardian imports checked at runtime, add it
  to `test_guardian_imports_do_not_load_hidden_modules`.
- Setup in a fresh container: `bash scripts/codex_setup.sh` (installs uv, syncs, checks
  data with `scripts/fetch_data.sh`, runs the fast tests).
