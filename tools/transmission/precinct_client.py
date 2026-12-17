#!/usr/bin/env python3
"""Precinct client for the precinct-return transmission-time study.

  send      send N signed precinct returns to the national receiver, one CSV row per send
  baseline  record tailscale pings to ban-1 as a CSV
  redact    copy stdin to stdout with IP addresses replaced
"""
import argparse
import csv
import http.client
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.parse

COLUMNS = [
    "run_id", "session", "precinct_label", "precinct", "seq", "link", "attempts", "status", "verdict",
    "t0", "t1", "t2", "tc", "ts", "t3",
    "transmit_ms", "verify_ms", "commit_ms", "server_ms", "total_ms", "theta_ms",
    "bytes_sent", "error",
]
METRICS = ["transmit_ms", "verify_ms", "commit_ms", "server_ms", "total_ms", "theta_ms"]
OK_STATUSES = ("committed", "already_committed")
DEFAULT_TAILSCALE = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"

_IPV6 = r"(?:[0-9A-Fa-f]{1,4}:){3,7}[0-9A-Fa-f]{0,4}|(?:[0-9A-Fa-f]{1,4}:)+:(?:[0-9A-Fa-f]{1,4}:?)*|::[0-9A-Fa-f]{1,4}"
_IPV4 = r"\b(?:\d{1,3}\.){3}\d{1,3}\b"
_REDACTIONS = [
    (re.compile(r"\[(?:%s)\]:\d+" % _IPV6), "<public-ip:port>"),
    (re.compile(_IPV4 + r":\d+"), "<public-ip:port>"),
    (re.compile(_IPV4), "<public-ip>"),
    (re.compile(r"(?<![\w:.])(?:%s)(?![\w:])" % _IPV6), "<public-ip>"),
]


def redact(text):
    for pattern, repl in _REDACTIONS:
        text = pattern.sub(repl, text)
    return text


def parse_link(output):
    m = re.search(r"via DERP\(([^)]+)\)", output)
    if m:
        return "relay:" + m.group(1)
    if re.search(r"^pong from .* via \S+ in ", output, re.M):
        return "direct"
    return "unknown"


def parse_rtt(output):
    m = re.search(r"^pong from .* in ([\d.]+)ms", output, re.M)
    return float(m.group(1)) if m else None


def tailscale_ping(binary, host, timeout=15):
    try:
        res = subprocess.run([binary, "ping", "-c", "1", host], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return res.stdout + res.stderr


def timing(t0, t1, t2, tc, ts, t3):
    total = (t3 - t0) / 1e6
    server = (ts - t1) / 1e6
    return {
        "verify_ms": round((t2 - t1) / 1e6, 6),
        "commit_ms": round((tc - t2) / 1e6, 6),
        "server_ms": round(server, 6),
        "total_ms": round(total, 6),
        "transmit_ms": round((total - server) / 2, 6),
        "theta_ms": round(((t1 - t0) + (ts - t3)) / 2 / 1e6, 6),
    }


def load_returns(directory):
    out = []
    for name in sorted(os.listdir(directory)):
        if name.endswith(".json"):
            with open(os.path.join(directory, name)) as f:
                ret = json.load(f)
            out.append((ret["precinct_id"], ret))
    if not out:
        raise SystemExit("no *.json returns in %s" % directory)
    return out


def return_url(url):
    parts = urllib.parse.urlsplit(url)
    if parts.path in ("", "/"):
        parts = parts._replace(path="/return")
    return parts


def post(parts, body, timeout):
    conn_cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(parts.hostname, parts.port, timeout=timeout)
    try:
        conn.request("POST", parts.path, body=body,
                     headers={"Content-Type": "application/json", "Connection": "close"})
        resp = conn.getresponse()
        data = resp.read()
    finally:
        conn.close()
    try:
        reply = json.loads(data)
    except ValueError:
        reply = {"error": data[:200].decode("utf-8", "replace")}
    return resp.status, reply


def send_with_retry(parts, body, timeout, retries, backoff):
    attempts, error = 0, ""
    while True:
        attempts += 1
        t0 = time.time_ns()
        try:
            code, reply = post(parts, body, timeout)
            t3 = time.time_ns()
            if code < 500 or attempts > retries:
                return {"attempts": attempts, "t0": t0, "t3": t3, "code": code, "reply": reply, "error": ""}
            error = "http %d: %s" % (code, reply.get("error", ""))
        except (OSError, http.client.HTTPException) as e:
            t3 = time.time_ns()
            error = "%s: %s" % (type(e).__name__, e)
            if attempts > retries:
                return {"attempts": attempts, "t0": t0, "t3": t3, "code": 0, "reply": {}, "error": error}
        time.sleep(backoff * attempts)


def verdict_text(verdict):
    if not isinstance(verdict, dict) or "pass" not in verdict:
        return ""
    if verdict["pass"]:
        return "pass"
    failed = [c.get("name", "?") for c in verdict.get("checks", []) if not c.get("pass")]
    return "fail:" + "+".join(failed)


def row_for(base, res, body_len):
    reply = res["reply"]
    row = dict(base, attempts=res["attempts"], t0=res["t0"], t3=res["t3"], bytes_sent=body_len)
    row["status"] = reply.get("status") or ("conn_error" if res["code"] == 0 else "http_%d" % res["code"])
    row["verdict"] = verdict_text(reply.get("verdict"))
    row["error"] = res["error"] or reply.get("error", "")
    stamps = [reply.get(k) for k in ("t1", "t2", "tc", "ts")]
    for k, v in zip(("t1", "t2", "tc", "ts"), stamps):
        row[k] = v if v is not None else ""
    if all(isinstance(v, int) for v in stamps):
        row.update(timing(res["t0"], *stamps, res["t3"]))
    else:
        row["total_ms"] = round((res["t3"] - res["t0"]) / 1e6, 6)
    return row


def percentile(sorted_vals, p):
    return sorted_vals[max(0, math.ceil(p * len(sorted_vals)) - 1)]


def summarize(rows):
    lines = ["%-12s %6s %10s %10s %10s %10s" % ("column", "n", "median", "p95", "p99", "worst")]
    for col in METRICS:
        vals = sorted(float(r[col]) for r in rows if r.get(col) not in (None, ""))
        if not vals:
            lines.append("%-12s %6d %10s %10s %10s %10s" % (col, 0, "-", "-", "-", "-"))
            continue
        worst = max(vals, key=abs) if col == "theta_ms" else vals[-1]
        lines.append("%-12s %6d %10.3f %10.3f %10.3f %10.3f" % (
            col, len(vals), percentile(vals, 0.5), percentile(vals, 0.95), percentile(vals, 0.99), worst))
    failed = [r for r in rows if r["status"] not in OK_STATUSES]
    retried = sum(1 for r in rows if int(r["attempts"]) > 1)
    links = sorted({r["link"] for r in rows})
    lines.append("sends %d  failures %d  retried %d  links %s" % (len(rows), len(failed), retried, ",".join(links)))
    for r in failed[:20]:
        lines.append("  failed seq %s %s %s %s" % (r["seq"], r["precinct"], r["status"], r["error"]))
    return "\n".join(lines)


def cmd_send(a):
    returns = load_returns(a.returns_dir)
    parts = return_url(a.url)
    ping_host = a.ping_host or parts.hostname
    run_id = a.run_id or time.strftime("%Y%m%dT%H%M%S") + "-" + a.precinct_label
    session = a.session or run_id
    interval = 1.0 / a.rate
    rows, link, next_start = [], "unknown", time.monotonic()
    with open(a.out, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        for i in range(a.n):
            if i % a.link_every == 0:
                link = parse_link(tailscale_ping(a.tailscale, ping_host))
            delay = next_start - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            next_start = time.monotonic() + interval
            precinct, ret = returns[i % len(returns)]
            seq = i + 1
            body = json.dumps({"session": session, "precinct": precinct, "seq": seq, "return": ret},
                              separators=(",", ":")).encode()
            res = send_with_retry(parts, body, a.timeout, a.retries, a.backoff)
            base = {"run_id": run_id, "session": session, "precinct_label": a.precinct_label,
                    "precinct": precinct, "seq": seq, "link": link}
            row = row_for(base, res, len(body))
            writer.writerow(row)
            f.flush()
            rows.append(row)
    print("run %s session %s -> %s" % (run_id, session, a.url))
    print(summarize(rows))
    return 0 if all(r["status"] in OK_STATUSES for r in rows) else 1


def cmd_baseline(a):
    with open(a.out, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["i", "t", "link", "rtt_ms"])
        for i in range(1, a.count + 1):
            out = tailscale_ping(a.tailscale, a.host)
            rtt = parse_rtt(out)
            writer.writerow([i, time.time_ns(), parse_link(out), "" if rtt is None else rtt])
            f.flush()
            if i < a.count:
                time.sleep(a.interval)
    return 0


def cmd_redact(_a):
    sys.stdout.write(redact(sys.stdin.read()))
    return 0


def parse_args(argv):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("send")
    s.add_argument("--url", required=True)
    s.add_argument("--returns-dir", required=True)
    s.add_argument("--n", type=int, required=True)
    s.add_argument("--rate", type=float, default=1.0)
    s.add_argument("--precinct-label", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--session")
    s.add_argument("--run-id")
    s.add_argument("--tailscale", default=DEFAULT_TAILSCALE)
    s.add_argument("--ping-host")
    s.add_argument("--link-every", type=int, default=50)
    s.add_argument("--timeout", type=float, default=30.0)
    s.add_argument("--retries", type=int, default=3)
    s.add_argument("--backoff", type=float, default=1.0)
    s.set_defaults(func=cmd_send)
    b = sub.add_parser("baseline")
    b.add_argument("--host", required=True)
    b.add_argument("--out", required=True)
    b.add_argument("--count", type=int, default=20)
    b.add_argument("--interval", type=float, default=1.0)
    b.add_argument("--tailscale", default=DEFAULT_TAILSCALE)
    b.set_defaults(func=cmd_baseline)
    r = sub.add_parser("redact")
    r.set_defaults(func=cmd_redact)
    a = p.parse_args(argv)
    if a.cmd == "send" and (a.rate <= 0 or a.n < 1 or a.link_every < 1 or a.retries < 0):
        p.error("--rate, --n and --link-every must be positive, --retries non-negative")
    return a


def main(argv=None):
    a = parse_args(sys.argv[1:] if argv is None else argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
