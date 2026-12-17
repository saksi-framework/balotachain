import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import session_returns as sr  # noqa: E402

DEMO = os.environ.get("SAKSI_DEMO", "")


def record(session, precinct, seq, ret):
    return {"key": "return/%s/%s/%d" % (session, precinct, seq), "return": ret,
            "verdict": {"precinct": precinct, "pass": True, "checks": []},
            "received_at": "2026-12-17T10:00:00Z", "tx_id": "tx%d" % seq}


class TestSessionReturns(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = os.path.join(self.tmp.name, "canvass")
        os.makedirs(os.path.join(self.src, "national"))
        os.makedirs(os.path.join(self.src, "precinct-01"))
        with open(os.path.join(self.src, "precinct-01", "authority.key"), "w") as f:
            f.write("secret")

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, records):
        listing = os.path.join(self.tmp.name, "list.json")
        with open(listing, "w") as f:
            json.dump(records, f)
        dst = os.path.join(self.tmp.name, "out")
        return sr.main([listing, self.src, dst]), dst

    def test_one_return_per_precinct_and_no_signing_key(self):
        a, b = {"precinct_id": "p01", "n": 1}, {"precinct_id": "p02", "n": 2}
        code, dst = self.run_main([record("s", "p01", 1, a), record("s", "p02", 2, b), record("s", "p01", 11, a)])
        self.assertEqual(code, 0)
        self.assertEqual(sorted(os.listdir(os.path.join(dst, "national", "returns"))), ["p01.json", "p02.json"])
        with open(os.path.join(dst, "national", "returns", "p01.json")) as f:
            self.assertEqual(json.load(f), a)
        self.assertFalse(os.path.exists(os.path.join(dst, "precinct-01", "authority.key")))

    def test_two_different_returns_for_one_precinct_is_refused(self):
        code, _ = self.run_main([record("s", "p01", 1, {"precinct_id": "p01", "n": 1}),
                                 record("s", "p01", 11, {"precinct_id": "p01", "n": 9})])
        self.assertEqual(code, 1)

    def test_empty_session_is_refused(self):
        code, _ = self.run_main([])
        self.assertEqual(code, 1)


@unittest.skipUnless(DEMO and os.access(DEMO, os.X_OK), "set SAKSI_DEMO to a saksi-demo with canvass-one")
class TestT7BatchCanvass(unittest.TestCase):
    def test_t7_round_of_ten_passes_batch_checks_with_e_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            election = os.path.join(tmp, "election")
            script = os.path.join(HERE, "..", "make-election.sh")
            res = subprocess.run(["bash", script, DEMO, election], env=dict(os.environ, VOTERS="100"),
                                 capture_output=True, text=True, timeout=600)
            self.assertEqual(res.returncode, 0, res.stderr)
            records = []
            for seq, name in enumerate(sorted(os.listdir(os.path.join(election, "returns"))), start=1):
                with open(os.path.join(election, "returns", name)) as f:
                    ret = json.load(f)
                records.append(record("t7", ret["precinct_id"], seq, ret))
            listing = os.path.join(tmp, "list.json")
            with open(listing, "w") as f:
                json.dump(records, f, separators=(",", ":"))
            dst = os.path.join(tmp, "session")
            self.assertEqual(sr.main([listing, os.path.join(election, "canvass"), dst]), 0)
            res = subprocess.run([DEMO, "audit-canvass", dst, "--out", dst], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            with open(os.path.join(dst, "canvass.json")) as f:
                canvass = json.load(f)
            self.assertTrue(canvass["pass"])
            self.assertEqual({c["verdict"] for c in canvass["checks"]}, {"pass"})
            self.assertEqual({c["E"] for c in canvass["national"]["contests"]}, {0})


if __name__ == "__main__":
    unittest.main()
