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
