# SPDX-License-Identifier: GPL-3.0-or-later
"""Makes tests/data/replay.json from a trial's saved tables: the prints in
date order, without file names, dates or anything else about them.

usage: make_replay.py <time-left data folder> <estimator data folder> <out>
"""

import csv
import glob
import json
import os
import re
import sys
from collections import defaultdict

CHECKS = ("0 layer1", "25", "50", "75", "90")
MESH, FLOW_NAME = "BED_MESH_CALIBRATE", "SM_PRINT_FLOW_CALIBRATE"
FLOW = range(320, 324)          # the U1's action codes: 320 + tool


def pairs(text):
    return dict(x.split(":") for x in text)


def steps(acts):
    """The calibrations among the logged actions: [name, begin, end]."""
    out = []
    for (t, a), (end, _) in zip(acts, acts[1:]):
        name = MESH if a.startswith("BED_") else \
            FLOW_NAME if a.endswith("FLOW_CALIBRATING") else None
        if name and out and out[-1][0] == name == MESH and out[-1][2] == t:
            out[-1][2] = end
        elif name:
            out.append([name, t, end])
    return out


def main(prints, tables, out):
    files = {}
    for line in open(os.path.join(tables, "motion-tables-rev2.txt")):
        f = line.rstrip("\n").split("|")
        g = pairs(f[9:13])
        files[int(f[1])] = dict(
            changed=int(f[2]), start=int(f[3]), end=int(f[4]),
            total=float(f[6]), before=float(f[7]),
            grid=[int(x) for x in f[8].split(",")],
            changes=[int(x) for x in g["tool"].split(",")],
            first=[int(x) for x in f[14][4:].split(",")])
    rows = defaultdict(dict)
    with open(os.path.join(prints, "per-print-per-checkpoint-rev1.csv")) as f:
        for r in csv.DictReader(f):
            rows[int(r["print"])][r["checkpoint"]] = r
    actions = {}
    for line in open(os.path.join(prints, "printer-events-rev1.txt")):
        i, _, rest = line.partition("|")
        actions[int(i)] = rest.split()
    timed = {}                      # job start -> steps the logs timed
    for path in glob.glob(os.path.join(prints, "saved-*-rev1.json")):
        for j in json.load(open(path)):
            timed[round(j["t0"])] = steps(j["act"])
    kept = []
    for i, c in rows.items():
        first = c.get("0 layer1") or c.get("0 start")
        r0 = c["0 start"]
        m = files.get(int(first["file_key"].split("|")[-1]))
        if m and m["changed"] > float(first["start"]) + 5:
            m = None                    # (another file by now)
        layer1 = float(r0["layer1_s"]) if r0["layer1_s"] else None
        acts = [(int(w[1:4]), float(w[4:])) for w in actions.get(i, ())
                if re.match(r"a\d{4,}$", w)]
        waited = float(r0["paused_s"]) > 0 or \
            any(w.startswith("cwaiting") for w in actions.get(i, ()))
        if layer1 is None:
            continue
        print_ = dict(
            order=float(first["start"]), layer1=layer1,
            mesh=int(r0["bed"]), clean=not waited,
            flow=len({a for a, t in acts if a in FLOW and t < layer1}),
            today=float(r0["prep_s"]), total_left=float(r0["left_s"]),
            today_all=float(r0["slicer"] or 0))
        for t in range(round(print_["order"]) - 5, round(print_["order"]) + 6):
            if t in timed:
                print_["timed"] = [s for s in timed[t] if s[2] <= layer1]
        if m and "0 layer1" in c:
            checks = {}
            for q in CHECKS:
                if q in c:
                    checks[q] = [round(float(c[q]["progress"]), 4),
                                 float(c[q]["left_s"])]
            whole = all(q in c and c[q]["m73"] and c[q]["blend"]
                        for q in CHECKS[:4])
            print_.update(
                {k: m[k] for k in ("total", "before", "grid", "changes",
                                   "first")},
                bytes=m["end"] - m["start"], checks=checks,
                paused=c["0 layer1"]["paused_after_layer1"] == "1",
                paused_s=float(c["0 layer1"]["paused_s"]),
                scored=whole and
                c["0 layer1"]["paused_after_layer1"] != "1",
                has90=bool(c.get("90", {}).get("m73")))
        kept.append(print_)
    kept.sort(key=lambda p: p["order"])
    for n, p in enumerate(kept, 1):
        del p["order"]
        p["name"] = f"print-{n:03}"
    with open(out, "w") as f:
        f.write("[\n" + ",\n".join(json.dumps(p, separators=(",", ":"))
                                   for p in kept) + "\n]\n")
    print(len(kept), "prints,", os.path.getsize(out), "bytes")


if __name__ == "__main__":
    main(*sys.argv[1:4])
