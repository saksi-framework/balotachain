#!/usr/bin/env bash
# Usage: [VOTERS=1000] [ELECTION_ID=tx-<date>] ./make-election.sh <saksi-demo> <out-dir>
# Generates one 10-precinct election and its 10 signed precinct returns:
#   <out-dir>/canvass/   audit-canvass layout (national/, precinct-NN/ with ledger read-back + close.json)
#   <out-dir>/returns/   pNN.json, the signed returns the precinct client sends
# The read-back is the generated ballots in the chain's nullifier order, as in
# tools/security/canvass/selftest.sh; it stands in for the national copy of the shared ledger.
set -euo pipefail

demo="${1:?usage: ./make-election.sh <saksi-demo> <out-dir>}"
out="${2:?usage: ./make-election.sh <saksi-demo> <out-dir>}"
voters="${VOTERS:-1000}"
election="${ELECTION_ID:-tx-$(date +%Y%m%d)}"
here="$(cd "$(dirname "$0")" && pwd)"
sorter="$here/../security/canvass/_sort_nullifier.py"

[ -x "$demo" ] || { echo "saksi-demo not executable: $demo" >&2; exit 2; }
[ -e "$out" ] && { echo "refusing to overwrite $out" >&2; exit 2; }
mkdir -p "$out/returns"
dir="$out/canvass"

"$demo" gen --stream "$dir" --precincts 10 --voters "$voters" --positions 3 \
  --candidates 4 --trustees 5 --threshold 3 --election-id "$election" \
  --distribution realistic >/dev/null

tip="$(printf '11%.0s' $(seq 1 32))"
for k in 01 02 03 04 05 06 07 08 09 10; do
  pdir="$dir/precinct-$k"
  mkdir -p "$pdir/ledger"
  python3 "$sorter" "$pdir/ballots.ndjson" "$pdir/ledger/ballots.ndjson"
  blk=$((100 + 10#$k))
  printf '{"close_block": %d, "close_tip_hash": "%s"}\n' "$blk" "$tip" > "$pdir/close.json"
  "$demo" sign-return "$pdir" --ledger "$pdir/ledger/ballots.ndjson" \
    --close-block "$blk" --tip-hash "$tip" --key "$pdir/authority.key" \
    --out "$out/returns/p$k.json" >/dev/null
  "$demo" canvass-one "$dir" "$out/returns/p$k.json" >/dev/null \
    || { echo "canvass-one refused p$k" >&2; exit 1; }
done

mkdir "$dir/national/returns"
cp "$out/returns/"*.json "$dir/national/returns/"
"$demo" audit-canvass "$dir" --out "$out/baseline" >/dev/null || { echo "baseline audit-canvass failed" >&2; exit 1; }
rm -r "$dir/national/returns"
echo "election $election: 10 signed returns in $out/returns, canvass layout in $dir"
