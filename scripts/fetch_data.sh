#!/usr/bin/env bash
# Data the simulator and tests need, made reproducible (idempotent).
#
#   bash scripts/fetch_data.sh            # check every input is present; fetch only what is missing
#   bash scripts/fetch_data.sh --rebuild  # re-download weather and rebuild city caches anyway
#
# Every input the simulator and tests read is small and already committed:
#   config/cities/cache/<city>/{roads.npz,anchors.json,residential.npy,meta.json}  (OSM, ODbL)
#   config/weather/<city>.csv   hourly 2 m temperature, Open-Meteo archive (CC BY 4.0)
#   docs/papers/Schimpe_2018_*.pdf  (reference only; nothing reads it)
# data/ (gitignored) holds only run outputs and data/osm_cache, the raw osmnx download cache
# used while rebuilding a city; nothing needs it to run. A missing file is rebuilt here:
# weather with curl, city caches with scripts/build_city.py (needs `uv sync --group sim`
# and network, ~5-15 min per city).
set -euo pipefail
cd "$(dirname "$0")/.."

REBUILD=0
[[ "${1:-}" == "--rebuild" ]] && REBUILD=1
fetched=()

weather() {  # city lat lon (the exact points in each CSV header), 2026-01-15 .. 2026-06-15
  local city=$1 lat=$2 lon=$3 out=config/weather/$1.csv
  if [[ -s $out && $REBUILD == 0 ]]; then echo "ok      $out"; return; fi
  local tmp
  tmp=$(mktemp)
  curl -fsS "https://archive-api.open-meteo.com/v1/archive?latitude=${lat}&longitude=${lon}&start_date=2026-01-15&end_date=2026-06-15&hourly=temperature_2m&timezone=Asia%2FKolkata" -o "$tmp"
  {
    echo "# Hourly 2 m temperature (degC), local time (Asia/Kolkata). Source: Open-Meteo historical"
    echo "# weather API (archive-api.open-meteo.com, CC BY 4.0), downloaded $(date +%F) for"
    echo "# lat ${lat}, lon ${lon}. 2026 values stand in for the same month-day in 2027."
    echo "time_local,temp_c"
    uv run python -c "import json,sys;h=json.load(open(sys.argv[1]))['hourly'];[print(f'{t},{v}') for t,v in zip(h['time'],h['temperature_2m'])]" "$tmp"
  } > "$out"
  rm -f "$tmp"
  fetched+=("$out")
  echo "fetched $out"
}

city() {
  local c=$1 d=config/cities/cache/$1 missing=0
  for f in roads.npz anchors.json residential.npy meta.json; do [[ -s $d/$f ]] || missing=1; done
  if [[ $missing == 0 && $REBUILD == 0 ]]; then echo "ok      $d"; return; fi
  uv run --group sim python scripts/build_city.py "$c"
  fetched+=("$d")
  echo "built   $d"
}

t0=$(date +%s)
weather delhi 28.576448 77.18678
weather gurugram 28.435852 77.01136
city delhi
city gurugram
[[ -s docs/papers/Schimpe_2018_J._Electrochem._Soc._165_A181.pdf ]] \
  && echo "ok      docs/papers/Schimpe_2018 (reference PDF)" \
  || echo "note    docs/papers/Schimpe_2018 PDF missing (reference only, not needed to run)"
echo "fetch_data: ${#fetched[@]} item(s) fetched or rebuilt in $(( $(date +%s) - t0 )) s"
