#!/usr/bin/env bash
# Random use of the real UI on made-up data, to find what nobody thought of testing (Bombadil):
#
#   npm install --no-save --prefix e2e/bombadil @antithesishq/bombadil@0.9.0     # once
#   (cd frontend && npm install && npm run build)                                # after frontend changes
#   ./e2e/bombadil/run.sh [seconds, default 60]
#
# Eight runs side by side, each with its own server, data and browser. Then report.py prints every
# distinct violation once with its evidence, and what was reached (also in out/<time>/report.txt, next
# to the traces: `bombadil browser inspect <trace>.bin`). Nothing reaches the network: see serve.py;
# the browser resolves no name at all. The servers' made-up data stays in out/<time>/tmp. Runs are random: none found is no proof, so not in CI.
#
# BOMBADIL=<binary>  CHROME=<binary>  PORT_BASE=18910 (run a second copy at the same time)
set -euo pipefail
cd "$(dirname "$0")/../.."
secs=${1:-60}
base=${PORT_BASE:-18900}
bombadil=${BOMBADIL:-e2e/bombadil/node_modules/.bin/bombadil}
[ -x "$bombadil" ] || bombadil=node_modules/.bin/bombadil
[ -x "$bombadil" ] || { echo "No Bombadil: npm install --no-save --prefix e2e/bombadil @antithesishq/bombadil@0.9.0" >&2; exit 1; }
[ -f frontend/dist/index.html ] || { echo "Build the UI first: (cd frontend && npm install && npm run build)" >&2; exit 1; }
chrome=${CHROME:-}
for c in google-chrome google-chrome-stable chromium "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"; do
  [ -n "$chrome" ] || chrome=$(command -v "$c" || true)
done
[ -n "$chrome" ] || { echo "No Chrome found: set CHROME=<binary>" >&2; exit 1; }
out=$PWD/e2e/bombadil/out/$(date +%Y%m%d-%H%M%S)-$base
mkdir -p "$out/tmp"
pids=()
trap 'kill "${pids[@]}" 2>/dev/null || true; wait 2>/dev/null || true' EXIT

# Links to other sites go nowhere, and Chrome's own background requests neither.
printf '#!/bin/sh\nexec "%s" --host-resolver-rules="MAP * ~NOTFOUND, EXCLUDE 127.0.0.1" "$@"\n' "$chrome" >"$out/tmp/chrome"
chmod +x "$out/tmp/chrome"
ORT_DISABLE_TELEMETRY=1 uv run python e2e/bombadil/fixtures.py  # see serve.py

runs=()
# name port width height path profiles (a height under 860 means a phone: see the spec)
campaigns=(
  "jobs $((base + 1)) 1280 900 / alex,kim"
  "jobs-phone $((base + 2)) 390 844 / kim"
  "applications $((base + 3)) 1280 900 /applications alex"
  "apply $((base + 4)) 1280 900 /apply/mcf%3A0 alex"
  "apply-phone $((base + 5)) 390 844 /apply/mcf%3A0 kim"
  "settings $((base + 6)) 1280 900 /settings alex"
  "settings-phone $((base + 7)) 390 844 /settings kim"
  "onboarding $((base + 8)) 1280 900 / sam"
)
for c in "${campaigns[@]}"; do
  read -r name port _ _ _ profiles <<<"$c"
  TMPDIR="$out/tmp" uv run python e2e/bombadil/serve.py --port "$port" --profiles "$profiles" >"$out/$name.server.log" 2>&1 &
  pids+=($!)
done
# Its own log, not the port: another program there would answer too, and be clicked through.
for i in "${!campaigns[@]}"; do
  read -r name port _ <<<"${campaigns[$i]}"
  until grep -q "Uvicorn running" "$out/$name.server.log"; do
    kill -0 "${pids[$i]}" 2>/dev/null || { tail -5 "$out/$name.server.log" >&2; echo "No server for $name on port $port (taken? set PORT_BASE)" >&2; exit 1; }
    sleep 0.2
  done
done
for c in "${campaigns[@]}"; do
  read -r name port width height path _ <<<"$c"
  CHROME="$out/tmp/chrome" "$bombadil" browser test --headless --no-sandbox --no-screenshots --width "$width" --height "$height" \
    --time-limit "${secs}s" --output-path "$out/$name.bin" "http://127.0.0.1:$port$path" e2e/bombadil/kiasume.bombadil.ts >"$out/$name.log" 2>&1 &
  runs+=($!)
done
wait "${runs[@]}" || true
uv run python e2e/bombadil/report.py "$out" "$bombadil" | tee "$out/report.txt"
echo "$out"
