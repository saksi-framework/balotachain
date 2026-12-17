# Precinct-return transmission time

Measures how long a signed precinct return takes to reach the national canvass: the precinct is the
MacBook at a venue (home, cafe, hotspot, degraded), the national canvass is ban-1 over Tailscale,
running `saksi-national` (saksi `packages/saksi-campaign/cmd/saksi-national`) in front of the
`saksi-canvass` chaincode. This is a later build on saksi main, separate from the study build 4a38a54.

## Precinct side (MacBook)

`precinct_client.py` (Python 3 standard library only) sends one envelope
`{session, precinct, seq, return}` per send to `POST <url>/return`, sequentially, at `--rate` sends per
second, round-robin over the signed returns in `--returns-dir`. A connection error, timeout or 5xx is
retried with the same envelope (same ledger key `return/<session>/<precinct>/<seq>`), so a retry can
only answer `already_committed`; `attempts` records how many tries a send took.

Columns of `sends.csv` (times in unix ns, durations in ms):

| column | meaning |
| --- | --- |
| `t0`, `t3` | request sent, reply received (Mac clock) |
| `t1`, `t2`, `tc`, `ts` | body received, checks done, commit status in, reply sent (ban-1 clock) |
| `verify_ms` | `t2 - t1` (includes the checker's process start-up) |
| `commit_ms` | `tc - t2` |
| `server_ms` | `ts - t1` |
| `total_ms` | `t3 - t0` (one clock) |
| `transmit_ms` | `(total - server) / 2`, one-way network time |
| `theta_ms` | `((t1 - t0) + (ts - t3)) / 2`, ban-1 clock minus Mac clock |
| `link` | `direct` or `relay:<DERP region>` from `tailscale ping`, refreshed at the start and every 50 sends |

Run at a venue:

```
PRECINCT=cafe ./run-transmission.sh 1000
```

Environment: `RATE` (default 1), `URL` (default `http://ban-1:8444`), `RETURNS_DIR` (default
`~/transmission/election/returns`), `TAILSCALE` (default the macOS app binary). The script first records
the venue baseline (`tailscale netcheck` with IP addresses replaced by `<public-ip:port>`, and 20
`tailscale ping`s), then runs the client. Output goes to
`docs/transmission/raw/<date>-<venue>/` (`netcheck.txt`, `ping.csv`, `sends.csv`, `summary.txt`); a second
run on the same day gets `-2`, `-3`. Nothing records Wi-Fi names, public IP addresses or account emails.

Tests: `python3 -m unittest discover -s tools/transmission -p 'test_*.py'`.

## National side (ban-1)

`ban1/national.sh` brings up the national canvass with Docker as the only host tool: the Fabric
binaries come from the fetched fabric-samples, Go and Rust run in containers, and the receiver runs in
the container `transmission-national` with host networking, bound to ban-1's Tailscale address.

Before the first run, ban-1 needs:

- `~/transmission/fabric-samples`: Fabric 2.5.15 samples with `bin/`, `config/` and the Fabric images
  pulled;
- a saksi checkout that contains PRs (a) `feat/canvass-one`, (b) `feat/canvass-chaincode` and
  (c) `feat/national-receiver` (one local branch merging the three), e.g. `~/transmission/saksi`;
- this balotachain branch, e.g. `~/transmission/balotachain`;
- Tailscale up, and the user in the `docker` group.

Run order (ban-1 unless marked Mac):

1. `tools/transmission/ban1/stop-extras.sh` prints what it would stop (the newh-events local Supabase
   stack, only if present); `stop-extras.sh --yes` stops it.
2. `tools/transmission/ban1/national.sh up ~/transmission/saksi`. The same steps one at a time:
   `images`, `build <saksi>`, `network`, `deploy <saksi>`, `election`, `stage`, `receiver`.
   `election` runs `make-election.sh` (one 10-precinct election, 10 signed returns) once into
   `~/transmission/work/election`; `stage` copies its canvass layout without the precinct signing keys
   to `~/transmission/work/canvass`, the national copy of each precinct's ledger read-back.
3. Mac: `scp -r ban-1:transmission/work/election/returns ~/transmission/election/`.
4. Mac: smoke round, `PRECINCT=home ./tools/transmission/run-transmission.sh 10`. The session id is
   the output folder name, e.g. `2026-12-18-home`.
5. `tools/transmission/ban1/national.sh canvass 2026-12-18-home`: reads the session's committed
   returns from the ledger (`ListSession`), keeps one per precinct, and runs `saksi-demo audit-canvass`
   (the batch checks: completeness, national_sum, accuracy, nullifier_unique). Expect every check to
   pass with E = 0. Output: `~/transmission/work/sessions/<session>/`.
6. Mac, at each venue: `PRECINCT=cafe ./tools/transmission/run-transmission.sh 1000`, then step 5 for
   that session. The receiver's per-request log is `~/transmission/work/logs/national-*.ndjson`.
7. `tools/transmission/ban1/national.sh down` removes the receiver container and runs the test-network's
   own `network.sh down` (its containers, volumes and chaincode images; it refuses if that script would
   prune Docker volumes). `network.sh down` removes every container labelled as Hyperledger Fabric and
   every `dev-peer*` chaincode container, so ban-1 must run no other Fabric network. Nothing else is
   removed: not other containers, not the build cache in `~/transmission/work/cache`, not the images.
8. `tools/transmission/ban1/start-extras.sh --yes` starts the Supabase stack again.

`make-election.sh <saksi-demo> <out-dir>` also runs on the Mac with a local saksi-demo build. Tests:
`SAKSI_DEMO=<saksi-demo> python3 -m unittest discover -s tools/transmission/ban1 -p 'test_*.py'` (the
T7 batch-canvass test is skipped without `SAKSI_DEMO`).
