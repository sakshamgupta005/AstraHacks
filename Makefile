.PHONY: up down seed sim sim-ff ingest api test test-unit loadcheck lint fmt demo demo-stop demo-live demo-replay scale-test districts

RUN := uv run

up:  ## Start Redpanda, TimescaleDB, Redis; create topics; run migrations
	docker compose up -d --wait redpanda timescaledb redis console
	docker compose --profile setup run --rm topics
	docker compose --profile setup run --rm migrate

down:
	docker compose --profile app --profile setup down

seed:  ## Write static entities (stations, drivers, batteries) to the DB
	$(RUN) python scripts/seed.py

sim:  ## Realtime simulator, 50k batteries, telemetry every 30 s
	$(RUN) python -m bg.sim.runner --mode realtime

sim-ff:  ## Fast-forward one week of history
	$(RUN) python -m bg.sim.runner --mode fast-forward --days 7

ingest:  ## Telemetry + swaps + charge-session consumers
	$(RUN) python -m bg.ingest.consumer --stream all

api:
	$(RUN) uvicorn bg.api.main:app --host 0.0.0.0 --port 8000

test:  ## Unit tests, plus the integration test when the stack is up
	$(RUN) pytest -q

test-unit:
	$(RUN) pytest -q -m "not integration"

loadcheck:  ## Day 1 acceptance: 10 min at 50k batteries + 60 s at 3x
	$(RUN) python scripts/loadcheck.py

lint:
	$(RUN) ruff check src tests scripts
	$(RUN) ruff format --check src tests scripts

fmt:
	$(RUN) ruff format src tests scripts
	$(RUN) ruff check --fix src tests scripts

# ---- Day 4 demo: its own compose project (bg-demo), so the dev stack is never touched ----
MPL_PYTHON ?= python
DEMO := docker compose -p bg-demo --profile app
STATION ?= STN0012
PROFILE ?= profiles/field_template.yaml

demo:  ## Whole stack in Docker: migrations, seeded demo world, ingest, ledger, scheduler, API
	$(DEMO) up -d --build --wait

demo-stop:  ## Stop the demo (volumes kept; add -v by hand for a clean start)
	$(DEMO) --profile sim stop

demo-live:  ## demo + 50k realtime simulator for SIM_MINUTES (default 10), then print sustained stats
	SIM_MINUTES=$${SIM_MINUTES:-10} $(DEMO) --profile sim up -d --build --wait
	$(RUN) python scripts/live_bench.py --minutes $${SIM_MINUTES:-10}

demo-replay:  ## Replay one station's day from a field profile: make demo-replay STATION=.. PROFILE=..
	$(RUN) python scripts/demo_replay.py --station $(STATION) --profile $(PROFILE)

scale-test:  ## 270k batteries at a 30 s cadence for 5 minutes
	SIM_BATTERIES=270000 DEMO_HISTORY_H=0 SIM_MINUTES=5 $(DEMO) --profile sim up -d --build --wait
	$(RUN) python scripts/live_bench.py --minutes 5

headline:  ## QUEUED: 20k x 14 d headline batch (hours); run only on "run headline"
	sh scripts/headline_batch.sh

districts:  ## Regenerate config/districts.geojson (simulation zones fallback)
	$(RUN) python -m bg.geo.districts

demo-record:  ## Twin demo: 20k, 14-day warm-up + 3 days, baseline / Guardian (~1 h); then figures
	$(RUN) python scripts/demo_record.py --name full
	$(MPL_PYTHON) scripts/warmup_figures.py demo/recordings/full docs/figures/warmup  # any Python with matplotlib
