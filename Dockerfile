# One image build, one target per service (shared base layer):
#   docker build --target api .   (ingest, ledger, scheduler, api, sim, tools)
FROM python:3.12-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_PROJECT_ENVIRONMENT=/usr/local PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY config ./config
COPY src ./src
COPY docs/savings.md ./docs/savings.md
RUN uv sync --frozen --no-dev
ENV BG_ROOT=/app

FROM base AS ingest
HEALTHCHECK --interval=5s --timeout=3s --retries=24 \
  CMD python -c "import os,redis,sys; r=redis.from_url(os.environ['REDIS_URL']); sys.exit(0 if any(r.scan_iter('ingest:stats:*')) else 1)"
CMD ["python", "-m", "bg.ingest.consumer", "--stream", "all"]

FROM base AS ledger
HEALTHCHECK --interval=10s --timeout=3s --retries=30 --start-period=30s \
  CMD python -c "import os,redis,sys; r=redis.from_url(os.environ['REDIS_URL']); sys.exit(0 if any(r.scan_iter('ledger:stats:*')) else 1)"
CMD ["python", "-m", "bg.ledger.worker", "--poll", "30"]

FROM base AS scheduler
HEALTHCHECK --interval=10s --timeout=3s --retries=30 --start-period=30s \
  CMD python -c "import os,redis,sys; r=redis.from_url(os.environ['REDIS_URL']); sys.exit(0 if r.exists('scheduler:stats') else 1)"
CMD ["python", "-m", "bg.scheduler.worker", "--interval", "30"]

FROM base AS api
EXPOSE 8000
HEALTHCHECK --interval=5s --timeout=3s --retries=24 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=2)"
CMD ["uvicorn", "bg.api.main:app", "--host", "0.0.0.0", "--port", "8000"]

FROM base AS sim
CMD ["python", "-m", "bg.sim.runner", "--mode", "realtime"]

# One-shot jobs: seeding the demo world, scripts.
FROM base AS tools
COPY scripts ./scripts
CMD ["python", "scripts/demo_seed.py"]
