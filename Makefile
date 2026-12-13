.PHONY: up down seed sim sim-ff ingest api test test-unit loadcheck lint fmt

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
