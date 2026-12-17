import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import precinct_client as pc  # noqa: E402

FIXED = {"t1": 1_000_000_000, "t2": 1_012_000_000, "tc": 1_250_000_000, "ts": 1_251_000_000}


class FakeReceiver:
    def __init__(self, mode="fixed", drop_first=0, delay=0.0):
        self.mode, self.drop_left, self.delay = mode, drop_first, delay
        self.bodies, self.in_flight, self.max_in_flight = [], 0, 0
        self.lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                t1 = time.time_ns()
                with fake.lock:
                    fake.in_flight += 1
                    fake.max_in_flight = max(fake.max_in_flight, fake.in_flight)
                try:
                    body = self.rfile.read(int(self.headers["Content-Length"]))
                    with fake.lock:
                        fake.bodies.append(json.loads(body))
                        drop = fake.drop_left > 0
                        fake.drop_left -= 1 if drop else 0
                    if drop:
                        self.close_connection = True
                        return
                    time.sleep(fake.delay)
                    env = json.loads(body)
                    status = "committed"
                    verdict = {"precinct": env["precinct"], "pass": True, "checks": []}
                    if fake.mode == "fixed":
                        times = dict(FIXED)
                    else:
                        t2 = time.time_ns()
                        times = {"t1": t1, "t2": t2, "tc": time.time_ns(), "ts": time.time_ns()}
                    out = json.dumps(dict(status=status, tx_id="tx-%d" % env["seq"], verdict=verdict, **times)).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(out)))
                    self.end_headers()
                    self.wfile.write(out)
                finally:
                    with fake.lock:
                        fake.in_flight -= 1

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def write_returns(d, n=10):
    for i in range(1, n + 1):
        pid = "p%02d" % i
        with open(os.path.join(d, pid + ".json"), "w") as f:
            json.dump({"election_id": "tx-" + pid, "precinct_id": pid, "record_count": 3}, f)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.returns = os.path.join(self.tmp.name, "returns")
        os.mkdir(self.returns)
        write_returns(self.returns)
        self.csv = os.path.join(self.tmp.name, "sends.csv")

    def tearDown(self):
        self.tmp.cleanup()

    def send(self, url, n, rate=50.0, extra=()):
        argv = ["send", "--url", url, "--returns-dir", self.returns, "--n", str(n), "--rate", str(rate),
                "--session", "s1", "--precinct-label", "test", "--out", self.csv,
                "--tailscale", os.path.join(self.tmp.name, "no-tailscale"), "--backoff", "0.05"] + list(extra)
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = pc.main(argv)
        with open(self.csv) as f:
            return code, list(csv.DictReader(f)), buf.getvalue()


class TestTiming(Base):
    def test_timing_formulas(self):
        t = pc.timing(t0=999_000_000, t1=1_000_000_000, t2=1_012_000_000, tc=1_250_000_000,
                      ts=1_251_000_000, t3=1_262_000_000)
        self.assertEqual(t["verify_ms"], 12.0)
        self.assertEqual(t["commit_ms"], 238.0)
        self.assertEqual(t["server_ms"], 251.0)
        self.assertEqual(t["total_ms"], 263.0)
        self.assertEqual(t["transmit_ms"], 6.0)
        self.assertEqual(t["theta_ms"], -5.0)

    def test_t8_csv_columns_against_fixed_server_times(self):
        fake = FakeReceiver("fixed")
        try:
            code, rows, out = self.send(fake.url, 3)
        finally:
            fake.close()
        self.assertEqual(code, 0)
        with open(self.csv) as f:
            self.assertEqual(next(csv.reader(f)), pc.COLUMNS)
        self.assertEqual(len(rows), 3)
        for r in rows:
            for c in pc.COLUMNS:
                self.assertIn(c, r)
            t0, t3 = int(r["t0"]), int(r["t3"])
            self.assertEqual((int(r["t1"]), int(r["t2"]), int(r["tc"]), int(r["ts"])),
                             (FIXED["t1"], FIXED["t2"], FIXED["tc"], FIXED["ts"]))
            self.assertEqual(float(r["verify_ms"]), 12.0)
            self.assertEqual(float(r["commit_ms"]), 238.0)
            self.assertEqual(float(r["server_ms"]), 251.0)
            total = (t3 - t0) / 1e6
            self.assertAlmostEqual(float(r["total_ms"]), total, places=3)
            self.assertAlmostEqual(float(r["transmit_ms"]), (total - 251.0) / 2, places=3)
            theta = ((FIXED["t1"] - t0) + (FIXED["ts"] - t3)) / 2 / 1e6
            self.assertAlmostEqual(float(r["theta_ms"]), theta, places=3)
            self.assertEqual(r["status"], "committed")
            self.assertEqual(r["verdict"], "pass")
            self.assertEqual(r["attempts"], "1")
            self.assertEqual(r["link"], "unknown")
            self.assertEqual(r["precinct_label"], "test")
            self.assertGreater(int(r["bytes_sent"]), 0)
        self.assertEqual([r["precinct"] for r in rows], ["p01", "p02", "p03"])
        self.assertEqual([r["seq"] for r in rows], ["1", "2", "3"])
        self.assertIn("transmit_ms", out)
        self.assertIn("failures 0", out)

    def test_t8_transmit_plus_server_matches_total_on_one_clock(self):
        fake = FakeReceiver("real", delay=0.02)
        try:
            code, rows, _ = self.send(fake.url, 2)
        finally:
            fake.close()
        self.assertEqual(code, 0)
        for r in rows:
            total, server = float(r["total_ms"]), float(r["server_ms"])
            self.assertGreaterEqual(server, 20.0)
            self.assertAlmostEqual(2 * float(r["transmit_ms"]) + server, total, places=3)
            self.assertLess(abs(float(r["theta_ms"])), total)


class TestRetry(Base):
    def test_t6_dropped_connection_retried_with_same_key(self):
        fake = FakeReceiver("fixed", drop_first=1)
        try:
            code, rows, _ = self.send(fake.url, 1)
        finally:
            fake.close()
        self.assertEqual(code, 0)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["attempts"], "2")
        self.assertEqual(rows[0]["status"], "committed")
        self.assertEqual(len(fake.bodies), 2)
        keys = {(b["session"], b["precinct"], b["seq"]) for b in fake.bodies}
        self.assertEqual(keys, {("s1", "p01", 1)})
        self.assertEqual(fake.bodies[0], fake.bodies[1])

    def test_unreachable_receiver_records_bounded_attempts(self):
        fake = FakeReceiver("fixed")
        url = fake.url
        fake.close()
        code, rows, out = self.send(url, 1, extra=["--retries", "2", "--timeout", "1"])
        self.assertEqual(code, 1)
        self.assertEqual(rows[0]["attempts"], "3")
        self.assertEqual(rows[0]["status"], "conn_error")
        self.assertNotEqual(rows[0]["error"], "")
        self.assertIn("failures 1", out)


class TestPacing(Base):
    def test_rate_is_sequential_and_spaced(self):
        fake = FakeReceiver("fixed")
        try:
            start = time.monotonic()
            code, rows, _ = self.send(fake.url, 5, rate=5.0)
            elapsed = time.monotonic() - start
        finally:
            fake.close()
        self.assertEqual(code, 0)
        self.assertEqual(len(rows), 5)
        self.assertGreaterEqual(elapsed, 0.78)
        self.assertEqual(fake.max_in_flight, 1)
        starts = [int(r["t0"]) for r in rows]
        gaps = [(b - a) / 1e9 for a, b in zip(starts, starts[1:])]
        self.assertTrue(all(g >= 0.18 for g in gaps), gaps)

    def test_round_robin_over_precincts(self):
        fake = FakeReceiver("fixed")
        try:
            _, rows, _ = self.send(fake.url, 12)
        finally:
            fake.close()
        self.assertEqual([r["precinct"] for r in rows][9:], ["p10", "p01", "p02"])


class TestLink(unittest.TestCase):
    def test_direct(self):
        out = "pong from ban-1 (100.101.102.103) via 192.0.2.7:41641 in 23ms\n"
        self.assertEqual(pc.parse_link(out), "direct")

    def test_direct_ipv6(self):
        out = "pong from ban-1 (100.101.102.103) via [2001:db8::5]:41641 in 9ms\n"
        self.assertEqual(pc.parse_link(out), "direct")

    def test_derp(self):
        out = ("pong from ban-1 (100.101.102.103) via DERP(sin) in 61ms\n"
               "direct connection not established\n")
        self.assertEqual(pc.parse_link(out), "relay:sin")

    def test_unknown(self):
        self.assertEqual(pc.parse_link("ping \"ban-1\" timed out\n"), "unknown")

    def test_rtt(self):
        self.assertEqual(pc.parse_rtt("pong from x (100.1.2.3) via DERP(hkg) in 104ms\n"), 104.0)
        self.assertIsNone(pc.parse_rtt("timeout"))


class TestRedact(unittest.TestCase):
    def test_ipv4_with_and_without_port(self):
        text = "\t* IPv4: yes, 203.0.113.5:41641\n\t* host 198.51.100.20\n"
        out = pc.redact(text)
        self.assertNotIn("203.0.113.5", out)
        self.assertNotIn("198.51.100.20", out)
        self.assertIn("yes, <public-ip:port>", out)
        self.assertIn("host <public-ip>", out)

    def test_ipv6(self):
        out = pc.redact("\t* IPv6: yes, [2001:db8:85a3::8a2e:370:7334]:41641\n\t* v6 fe80::1\n")
        self.assertNotIn("2001:db8", out)
        self.assertNotIn("fe80::1", out)
        self.assertIn("<public-ip:port>", out)

    def test_keeps_times_and_latencies(self):
        text = "\t* Time: 2026-12-17T10:11:12.5Z\n\t* Time: 2026-12-17 10:11:12.5 +0000 UTC\n\t\t- sin: 40.1ms (Singapore)\n"
        self.assertEqual(pc.redact(text), text)


FAKE_TAILSCALE = """#!/bin/sh
case "$1" in
  netcheck) printf 'Report:\\n\\t* UDP: true\\n\\t* IPv4: yes, 203.0.113.5:41641\\n\\t* IPv6: yes, [2001:db8::7]:41641\\n\\t* Nearest DERP: Singapore\\n' ;;
  ping) echo "pong from ban-1 (100.101.102.103) via 203.0.113.9:41641 in 7ms" ;;
esac
"""


class TestRunScript(Base):
    def test_outputs_and_no_public_ip(self):
        ts = os.path.join(self.tmp.name, "tailscale")
        with open(ts, "w") as f:
            f.write(FAKE_TAILSCALE)
        os.chmod(ts, 0o755)
        root = os.path.join(self.tmp.name, "raw")
        fake = FakeReceiver("fixed")
        env = dict(os.environ, PRECINCT="home", RATE="50", URL=fake.url, RETURNS_DIR=self.returns,
                   TAILSCALE=ts, OUT_ROOT=root, PING_INTERVAL="0")
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "run-transmission.sh")
        try:
            for _ in range(2):
                res = subprocess.run(["bash", script, "3"], env=env, capture_output=True, text=True, timeout=120)
                self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        finally:
            fake.close()
        runs = sorted(os.listdir(root))
        self.assertEqual(len(runs), 2)
        self.assertTrue(runs[0].endswith("-home") and runs[1].endswith("-home-2"), runs)
        out = os.path.join(root, runs[0])
        self.assertEqual(sorted(os.listdir(out)), ["netcheck.txt", "ping.csv", "sends.csv", "summary.txt"])
        for name in os.listdir(out):
            with open(os.path.join(out, name)) as f:
                text = f.read()
            self.assertNotIn("203.0.113", text, name)
            self.assertNotIn("2001:db8", text, name)
        with open(os.path.join(out, "ping.csv")) as f:
            pings = list(csv.DictReader(f))
        self.assertEqual(len(pings), 20)
        self.assertEqual({p["link"] for p in pings}, {"direct"})
        with open(os.path.join(out, "sends.csv")) as f:
            self.assertEqual({r["link"] for r in csv.DictReader(f)}, {"direct"})


if __name__ == "__main__":
    unittest.main()
