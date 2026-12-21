# Precinct-return transmission test: session records

Raw records behind the transmission results in the manuscript (Tables 4.15 and 4.16, Figure 4.12). All voters and ballots are synthetic. This is a later build, separate from the study build.

| Folder | Network | Used in results |
|---|---|---|
| `raw/2026-12-21-home-lan` | Local network | Yes |
| `raw/2026-12-17-cafe` | External public Wi-Fi | Yes |
| `raw/2026-12-21-hotspot` | Mobile hotspot (LTE) | Yes |
| `raw/2026-12-21-throttled` | Mobile hotspot, throttled to a 3G profile | Yes |
| `raw/2026-12-21-home-aborted` | Local network, stopped by the operator | No, kept for the record |

In each session, `sends.csv` has one row per return with the per-stage times, `summary.txt` the medians and percentiles, `ping.csv` and `netcheck.txt` the network baseline, and `national/` the national server's log and the canvass session. `network-fingerprint.txt` is a salted hash that shows the sessions used different public networks without publishing an address.

Public addresses, the server's home path and the names of unrelated services are masked in the text notes. No measurement was changed. The trial run made while setting up the first session is not included.
