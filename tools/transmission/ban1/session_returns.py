#!/usr/bin/env python3
"""Turn a session's ListSession output into an audit-canvass dir.

  session_returns.py <list.json> <staged canvass dir> <out dir>

Copies the staged canvass dir to <out dir> (without precinct signing keys) and writes one
national/returns/<precinct>.json per precinct from the committed returns. Every resend of a
precinct must carry the same return; a precinct with two different returns is refused.
"""
import collections
import json
import os
import shutil
import sys


def load_records(path):
    with open(path) as f:
        records = json.load(f)
    out = collections.OrderedDict()
    for rec in records:
        ret = rec["return"]
        if isinstance(ret, str):
            ret = json.loads(ret)
        precinct = rec["key"].split("/")[2]
        out.setdefault(precinct, []).append(ret)
    return out


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    listing, src, dst = argv
    by_precinct = load_records(listing)
    if not by_precinct:
        print("session has no committed returns", file=sys.stderr)
        return 1
    conflicts = [p for p, rets in by_precinct.items() if any(r != rets[0] for r in rets[1:])]
    if conflicts:
        print("precincts with two different returns: %s" % ", ".join(conflicts), file=sys.stderr)
        return 1
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("authority.key", "returns"))
    returns_dir = os.path.join(dst, "national", "returns")
    os.makedirs(returns_dir)
    for precinct, rets in by_precinct.items():
        with open(os.path.join(returns_dir, precinct + ".json"), "w") as f:
            json.dump(rets[0], f)
    total = sum(len(r) for r in by_precinct.values())
    print("%d committed returns, %d precincts -> %s" % (total, len(by_precinct), returns_dir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
