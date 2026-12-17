#!/usr/bin/env bash
# National canvass for the transmission study on ban-1 (Linux, Docker only on the host).
# Usage: ./national.sh <step> [args]
#   images                  build the tools (Go + jq) and runtime (Debian + python3) images
#   build <saksi>           build saksi-demo (rust image) and saksi-national (tools image) into $WORK/bin
#   network                 fabric-samples test-network up, one channel $CHANNEL
#   deploy <saksi>          go mod vendor + deployCC saksi-canvass on $CHANNEL (inside the tools image)
#   election                generate the 10-precinct election into $WORK/election
#   stage [<election-dir>]  copy its canvass layout, without signing keys, to $WORK/canvass
#   receiver                start saksi-national on $ADDR:$PORT (container transmission-national)
#   up <saksi>              images, build, network, deploy, election (if missing), stage, receiver
#   canvass <session>       batch checks over one session's committed returns
#   status | down
# Env: SAMPLES (~/transmission/fabric-samples), WORK (~/transmission/work), CHANNEL (saksi),
#      PORT (8444), ADDR (tailscale ip -4)
set -euo pipefail

SAMPLES="${SAMPLES:-$HOME/transmission/fabric-samples}"
WORK="${WORK:-$HOME/transmission/work}"
CHANNEL="${CHANNEL:-saksi}"
PORT="${PORT:-8444}"
CC="saksi-canvass"
CC_POLICY="OR('Org1MSP.peer')"
TOOLS_IMAGE=transmission-tools:1
RUNTIME_IMAGE=transmission-runtime:1
RECEIVER=transmission-national
LABEL=transmission=ban1

here="$(cd "$(dirname "$0")" && pwd)"
tools="$(cd "$here/../.." && pwd)"
net="$SAMPLES/test-network"
org1="$net/organizations/peerOrganizations/org1.example.com"
peer_ca="$org1/peers/peer0.org1.example.com/tls/ca.crt"
uid="$(id -u):$(id -g)"
go_env=(-e GOPATH=/cache/go -e GOCACHE=/cache/go/build -v "$WORK/cache:/cache")

die() { echo "national.sh: $*" >&2; exit 1; }
run() { docker run --rm --user "$uid" -e HOME=/tmp --label "$LABEL" "$@"; }
saksi_dir() { [ -d "${1:-}/packages/saksi-canvass-cc" ] || die "not a saksi checkout with saksi-canvass-cc: ${1:-}"; cd "$1" && pwd; }
fabric_up() { [ -n "$(docker ps -q --filter name=^/peer0.org1.example.com$)" ]; }

cmd_images() {
  docker build --label "$LABEL" -t "$TOOLS_IMAGE" - <<'EOF'
FROM golang:1.23-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends jq && rm -rf /var/lib/apt/lists/*
EOF
  docker build --label "$LABEL" -t "$RUNTIME_IMAGE" - <<'EOF'
FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends python3 ca-certificates && rm -rf /var/lib/apt/lists/*
EOF
}

cmd_build() {
  local saksi; saksi="$(saksi_dir "${1:-}")"
  mkdir -p "$WORK/bin" "$WORK/cache/cargo" "$WORK/cache/target" "$WORK/cache/go"
  run -v "$saksi:/src" -v "$WORK/cache:/cache" -w /src -e CARGO_HOME=/cache/cargo \
    -e CARGO_TARGET_DIR=/cache/target rust:1-bookworm \
    sh -c 'RUSTUP_TOOLCHAIN="$(rustup default | cut -d" " -f1)" cargo build --release -p saksi-demo'
  cp "$WORK/cache/target/release/saksi-demo" "$WORK/bin/saksi-demo"
  run "${go_env[@]}" -v "$saksi:/src" -v "$WORK/bin:/out" -w /src/packages/saksi-campaign -e CGO_ENABLED=0 \
    "$TOOLS_IMAGE" go build -o /out/saksi-national ./cmd/saksi-national
  echo "built: $WORK/bin/saksi-demo $WORK/bin/saksi-national"
}

cmd_network() {
  [ -x "$net/network.sh" ] || die "test-network not found under $SAMPLES"
  fabric_up && die "a Fabric network is already up; run ./national.sh down first"
  (cd "$net" && ./network.sh up createChannel -c "$CHANNEL")
}

cmd_deploy() {
  local saksi; saksi="$(saksi_dir "${1:-}")"
  fabric_up || die "Fabric network is not up; run ./national.sh network"
  mkdir -p "$WORK/cache/go"
  run "${go_env[@]}" -v "$saksi:$saksi" -w "$saksi/packages/saksi-canvass-cc" "$TOOLS_IMAGE" go mod vendor
  run "${go_env[@]}" --network host -v "$saksi:$saksi" -v "$SAMPLES:$SAMPLES" -w "$net" "$TOOLS_IMAGE" \
    ./network.sh deployCC -c "$CHANNEL" -ccn "$CC" -ccp "$saksi/packages/saksi-canvass-cc" -ccl go -ccep "$CC_POLICY"
}

cmd_election() {
  [ -x "$WORK/bin/saksi-demo" ] || die "run ./national.sh build first"
  run -v "$WORK:$WORK" -v "$tools:$tools:ro" "$RUNTIME_IMAGE" \
    bash "$tools/transmission/make-election.sh" "$WORK/bin/saksi-demo" "$WORK/election"
  echo "copy the returns to the MacBook: scp -r ban-1:$WORK/election/returns ~/transmission/election/"
}

cmd_stage() {
  local src="${1:-$WORK/election}/canvass"
  [ -f "$src/national/registry.json" ] || die "no canvass layout at $src"
  rm -rf "$WORK/canvass"
  cp -R "$src" "$WORK/canvass"
  find "$WORK/canvass" -name authority.key -delete
  rm -rf "$WORK/canvass/national/returns"
  echo "staged: $WORK/canvass"
}

cmd_receiver() {
  local addr="${ADDR:-}" cert key
  if [ -z "$addr" ] && command -v tailscale >/dev/null; then addr="$(tailscale ip -4 | head -n1)"; fi
  [ -n "$addr" ] || die "set ADDR to ban-1's Tailscale IPv4"
  [ -d "$WORK/canvass" ] || die "run ./national.sh stage first"
  fabric_up || die "Fabric network is not up"
  [ -z "$(docker ps -aq --filter "name=^/$RECEIVER$")" ] || die "$RECEIVER exists; run ./national.sh down or docker rm -f $RECEIVER"
  cert="$(find "$org1/users/User1@org1.example.com/msp/signcerts" -type f | head -n1)"
  key="$(find "$org1/users/User1@org1.example.com/msp/keystore" -type f | head -n1)"
  mkdir -p "$WORK/logs"
  docker run -d --name "$RECEIVER" --label "$LABEL" --network host --user "$uid" -e HOME=/tmp \
    -v "$WORK:$WORK" -v "$net/organizations:$net/organizations:ro" "$RUNTIME_IMAGE" \
    "$WORK/bin/saksi-national" --addr "$addr:$PORT" --canvass-dir "$WORK/canvass" \
    --demo "$WORK/bin/saksi-demo" --log "$WORK/logs/national-$(date +%Y%m%dT%H%M%S).ndjson" \
    --fabric-tls-cert "$peer_ca" --fabric-cert "$cert" --fabric-key "$key" \
    --fabric-channel "$CHANNEL" --fabric-chaincode "$CC" >/dev/null
  sleep 2
  run --network host "$TOOLS_IMAGE" curl -fsS "http://$addr:$PORT/healthz" \
    || { docker logs "$RECEIVER" >&2; die "receiver is not answering on $addr:$PORT"; }
  echo; echo "receiver: http://$addr:$PORT/return (logs: $WORK/logs)"
}

cmd_canvass() {
  local s="${1:-}" d
  case "$s" in "" | *[!A-Za-z0-9._-]*) die "usage: canvass <session> ([A-Za-z0-9._-])" ;; esac
  d="$WORK/sessions/$s"
  [ -e "$d" ] && die "$d exists"
  mkdir -p "$d"
  run --network host -v "$SAMPLES:$SAMPLES:ro" -w "$net" -e FABRIC_CFG_PATH="$SAMPLES/config" \
    -e CORE_PEER_TLS_ENABLED=true -e CORE_PEER_LOCALMSPID=Org1MSP -e CORE_PEER_ADDRESS=localhost:7051 \
    -e CORE_PEER_TLS_ROOTCERT_FILE="$peer_ca" -e CORE_PEER_MSPCONFIGPATH="$org1/users/User1@org1.example.com/msp" \
    "$TOOLS_IMAGE" "$SAMPLES/bin/peer" chaincode query -C "$CHANNEL" -n "$CC" \
    -c "{\"Args\":[\"ListSession\",\"$s\"]}" > "$d/list.json"
  run -v "$WORK:$WORK" -v "$here:$here:ro" "$RUNTIME_IMAGE" \
    python3 "$here/session_returns.py" "$d/list.json" "$WORK/canvass" "$d/canvass"
  local status=0
  run -v "$WORK:$WORK" "$RUNTIME_IMAGE" "$WORK/bin/saksi-demo" audit-canvass "$d/canvass" --out "$d" >/dev/null || status=$?
  cat "$d/canvass-checks.csv"
  return "$status"
}

cmd_up() {
  local saksi; saksi="$(saksi_dir "${1:-}")"
  cmd_images; cmd_build "$saksi"; cmd_network; cmd_deploy "$saksi"
  [ -d "$WORK/election" ] || cmd_election
  cmd_stage; cmd_receiver
}

cmd_status() {
  docker ps --filter label=service=hyperledger-fabric --format '{{.Names}}\t{{.Status}}'
  docker ps -a --filter "name=^/$RECEIVER$" --format '{{.Names}}\t{{.Status}}'
}

cmd_down() {
  if [ -n "$(docker ps -aq --filter "name=^/$RECEIVER$")" ]; then docker rm -f "$RECEIVER" >/dev/null; fi
  [ -x "$net/network.sh" ] || die "test-network not found under $SAMPLES"
  if grep -Eq 'volume prune|system prune' "$net/network.sh"; then
    die "$net/network.sh down would prune Docker volumes; stop it by hand"
  fi
  (cd "$net" && ./network.sh down)
}

step="${1:-}"; [ $# -gt 0 ] && shift
case "$step" in
  images | build | network | deploy | election | stage | receiver | up | canvass | status | down) "cmd_$step" "$@" ;;
  *) sed -n '2,16p' "$0"; exit 2 ;;
esac
