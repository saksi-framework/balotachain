#!/usr/bin/env bash
# Usage: PRECINCT=<venue label> [RATE=1] [URL=http://ban-1:8444] [RETURNS_DIR=...] ./run-transmission.sh <N>
# Records the venue's Tailscale baseline, then sends N precinct returns to the national receiver.
# Output: docs/transmission/raw/<date>-<venue>[-k]/{netcheck.txt,ping.csv,sends.csv,summary.txt}
set -euo pipefail

n="${1:?usage: PRECINCT=<venue> ./run-transmission.sh <N>}"
venue="${PRECINCT:?set PRECINCT to the venue label, e.g. PRECINCT=cafe}"
rate="${RATE:-1}"
url="${URL:-http://ban-1:8444}"
returns="${RETURNS_DIR:-$HOME/transmission/election/returns}"
tailscale="${TAILSCALE:-/Applications/Tailscale.app/Contents/MacOS/Tailscale}"

case "$venue" in
  *[!a-z0-9-]* | "") echo "PRECINCT must be lowercase letters, digits and '-'" >&2; exit 2 ;;
esac
case "$n" in
  *[!0-9]* | 0) echo "N must be a positive integer" >&2; exit 2 ;;
esac
[ -d "$returns" ] || { echo "RETURNS_DIR not found: $returns" >&2; exit 2; }
[ -x "$tailscale" ] || { echo "tailscale binary not found: $tailscale (set TAILSCALE)" >&2; exit 2; }

here="$(cd "$(dirname "$0")" && pwd)"
client="$here/precinct_client.py"
root="${OUT_ROOT:-$(cd "$here/../.." && pwd)/docs/transmission/raw}"
host="$(python3 -c 'import sys, urllib.parse; print(urllib.parse.urlsplit(sys.argv[1]).hostname)' "$url")"

out="$root/$(date +%F)-$venue"
k=2
while [ -e "$out" ]; do out="$root/$(date +%F)-$venue-$k"; k=$((k + 1)); done
mkdir -p "$out"
echo "output: $out"

echo "baseline: tailscale netcheck"
"$tailscale" netcheck 2>&1 | python3 "$client" redact > "$out/netcheck.txt" || true
echo "baseline: 20 tailscale pings to $host"
python3 "$client" baseline --tailscale "$tailscale" --host "$host" --count 20 --interval "${PING_INTERVAL:-1}" --out "$out/ping.csv"

echo "sending $n returns at $rate/s to $url"
status=0
python3 "$client" send --url "$url" --returns-dir "$returns" --n "$n" --rate "$rate" \
  --precinct-label "$venue" --run-id "$(basename "$out")" --tailscale "$tailscale" \
  --out "$out/sends.csv" | tee "$out/summary.txt" || status=$?
exit "$status"
