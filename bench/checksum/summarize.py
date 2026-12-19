#!/usr/bin/env python3
"""Reconstruct paired checksum and guest results, keeping rejected window counts."""
from collections import defaultdict
import gzip
import json
import math
from pathlib import Path
import statistics as st
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from bench_report import window_metrics


def spread(samples):
    return st.stdev(samples) if len(samples) > 1 else float("nan")


def compare(values, names):
    for arm, group in sorted(values.items()):
        a, b = (group[name] for name in names)
        matched = a.keys() & b.keys()
        print(arm, "matched pairs", len(matched), "unmatched", sorted(a.keys() ^ b.keys()))
        if not matched:
            continue
        keys = a[min(matched)][0].keys()
        for key in keys:
            x, y = ([st.median(w[key] for w in side[pair]) for pair in sorted(matched)]
                    for side in (a, b))
            wins = sum(l < r for l, r in zip(x, y))
            ties = sum(l == r for l, r in zip(x, y))
            n = len(x) - ties
            p = min(1, 2 * sum(math.comb(n, i) for i in range(min(wins, n - wins) + 1)) / 2**n)
            print(f"  {key:14} {st.median(x):10.3f} -> {st.median(y):10.3f}   "
                  f"sd {spread(x):.3f}, {spread(y):.3f}   higher {wins} tied {ties} sign p={p:.5f}")


def summarize(path):
    op = gzip.open if path.suffix == ".gz" else open
    with op(path, "rt") as f:
        rows = [json.loads(line) for line in f]
    values = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    if "cpu" in rows[0]:
        names = list(dict.fromkeys(w["commit"] for w in rows[1:]))
        for w in rows[1:]:
            m = dict(zip(("p50_ns", "p95_ns", "p99_ns", "p999_ns", "max_ns"), w["latency_ns"]))
            m.update(gib_s=w["length"] * w["operations"] * 1e9 / (2**30 * w["wall_ns"]),
                     cpu_ns=w["cpu_ns"] / w["operations"], peak_kib=w["peak_kib"],
                     timed_pct=w["checksum_ns"] * 100 / w["wall_ns"])
            values[w["length"]][w["commit"]][w["pair"]].append(m)
    else:
        names = ["serial", "four"]
        accepted = sum(w["accepted"] for w in rows)
        print("accepted", accepted, "rejected", len(rows) - accepted)
        print("median foreign, QEMU wait ms/s",
              *(round(st.median(w[k] for w in rows), 3) for k in ("foreign_ms_per_s", "qemu_wait_ms_per_s")))
        for w in rows:
            g = w["guest"]
            if int(g["bad"]) or int(g["nlat"]) != int(g["cmds"]):
                raise ValueError("bad completion or truncated sample")
            if not w["accepted"]:
                continue
            stats = window_metrics(w)
            m = {k: stats[k] for k in ("kcmd_s", "main_us", "vcpu_us", "host_us", "main_util", "exits")}
            m.update({k + "_us": int(g["lat_" + k]) / 1000 for k in ("p50", "p95", "p99", "p999", "max")})
            values[g["arm"]][w["build"]][w["boot"] // 2].append(m)
    if len(names) != 2:
        raise ValueError("expected two revisions in a paired run")
    print("before, after", *names)
    compare(values, names)


if __name__ == "__main__":
    for name in sys.argv[1:]:
        summarize(Path(name))
