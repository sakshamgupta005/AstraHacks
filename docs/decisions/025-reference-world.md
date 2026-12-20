# ADR 025: Reference world N_min, curves over stock, named stress worlds, seed blocks

Date: 2026-12-20 (Session 10, Part 0). Status: accepted (user decision).

## Context
Session 9 Part 1 (c3c0a5f): at 2.7 packs per driver (5,000 packs) the baseline fails 34 %
of driver visits, which cannot be today's operation. N_min = 8,000 packs (4.3 per driver)
is the smallest stock at which the baseline meets 1 % failed visits network-wide and 3 % at
every station with 100+ visits (seeds 43-44; acceptance log, Session 9 Part 1).

## Decision
1. **Headline reference world = N_min**: 8,000 packs, 1,852 drivers, 44 stations, stock
   spread by station demand. It is the most conservative stock level at which baseline
   service is believable.
2. Every headline result is also reported as a **curve over 1.0x, 1.25x and 1.5x N_min**
   (8,000 / 10,000 / 12,000 packs), never as one point.
3. 2.7 packs per driver stays an **unverified assumption**. The 5,000-pack world is a
   **diagnostic world** only (Session 10 Part 1b), never a pitch number.
4. **Named stress worlds:** seed 48 (ADR 023, low-stock stress) and **seed 45, "surge
   station"** (a demand surge at one station that no stock level fixes). Neither is dropped
   from averages silently: results are reported with and without each.
5. **Seed blocks:**
   - Claude Code tuning: 43-52 (unchanged).
   - Already used for blind tests, never reuse: 16042-20042, and every other seed named in
     `docs/acceptance_log.md` (1042-5042, 6042-10042, 11042-15042 registered, 21042-23042).
   - Codex learning worlds (branch `codex/learning`): train 100-999, validation
     50000-50099, sealed test 60000-69999. Claude Code never uses these.
   - Future Claude Code blind tests: register new seeds from 400000 upward.

## Consequences
- Session 10 numbers are development numbers on tuning seeds unless a registered blind
  test says otherwise.
- `AGENTS.md` seed line updated to match (logged in the acceptance log).
