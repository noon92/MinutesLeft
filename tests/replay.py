# SPDX-License-Identifier: GPL-3.0-or-later
"""Replays the recorded prints in date order with this library: each is
predicted only from those before it. `python3 tests/replay.py` prints the
averages; test_replay.py checks them."""

import json
import os
import statistics

try:
    from . import support
except ImportError:
    import support

core = support.module()
CHECKS = ("0 layer1", "25", "50", "75", "90")
TRIAL = {"0 layer1": .40, "25": .32, "50": .25, "75": .16, "90": .10}
MESH, FLOW = "BED_MESH_CALIBRATE", "SM_PRINT_FLOW_CALIBRATE"
POINTS = 121        # the U1's files ask for PROBE_COUNT=11,11


def load():
    with open(os.path.join(support.DATA, "replay.json")) as f:
        return json.load(f)


def job(p):
    """The print as a reader would have described it. The saved tables have
    41 points and count what is left at the checkpoints only, so the changes
    are put halfway between two of them."""
    size = p["bytes"]
    later = []
    marks = (.0, .25, .5, .75, .9, 1.)
    for name, key in ((core.TOOL_CHANGE, "changes"),
                      (core.FIRST_USE, "first")):
        left = p[key] + [0]
        for i in range(5):
            if left[i] > left[i + 1]:
                later.append((int(size * (marks[i] + marks[i + 1]) / 2),
                              core.Step(name, left[i] - left[i + 1])))
    moves = core.Table(0, size, [max(0, g - p["before"]) for g in
                                 p["grid"][:-1]] + [p["total"] - p["before"]])
    return core.Job(core.MOTION, before(p), p["before"], moves, later)


def before(p):
    out = []
    if p["mesh"]:
        out.append(core.Step(MESH, POINTS))
    if p["flow"]:
        out += [core.Step(FLOW)] * p["flow"]
    return out


def events(p, end=True):
    """What a host would have seen. Only a few prints' calibrations were
    timed (in the logs that were kept)."""
    t = p["layer1"]
    out = [(0., "start")]
    for name, a, b in p.get("timed", ()):
        out += [(a, "begin", name), (b, "end", name)]
    out.append((t, "layer1"))
    if not end:
        return out
    left = p["checks"]["0 layer1"][1]
    return out + [(t + left, "finish")]


def replay(prints=None, learner=None, adapt=None):
    """{checkpoint: [miss in minutes, ...]}"""
    learner = learner or core.Learner()
    miss = {q: [] for q in CHECKS}
    for p in prints or load():
        if "grid" not in p:
            continue
        j = job(p)
        if p["scored"]:
            c = learner.plan(j)
            c.layer1(p["layer1"])
            for q in CHECKS:
                if q in p["checks"] and (q != "90" or p["has90"]):
                    share, real = p["checks"][q]
                    where = 0 if q == "0 layer1" else share * p["bytes"]
                    miss[q].append((c.left(p["layer1"], where) - real) / 60)
        if not p["paused"]:         # (what was going on isn't recorded)
            row = core.row_from_events(j, events(p))
            learner.learn(adapt(row) if adapt else row)
    return miss


# The figures Pushraker has for the U1, as a host may give them
START = {"(rest)": 282., MESH: 6.5 * 60 / POINTS, FLOW: 3.9 * 60}


def replay_start(start=None, steps=before):
    """The same at the job's start, preparation included, on the prints
    that nothing held up: {"preparation": [...], "whole": [...], and the
    same with "today": the times that Pushraker told}, minutes off.
    ("today whole" has its preparation and this library's printing.)"""
    learner = core.Learner(start)
    miss = {k: [] for k in ("preparation", "today preparation", "whole",
                            "today whole")}
    for p in load():
        known = "grid" in p and not p["paused"]
        j = job(p) if known else core.Job(core.PRINTER)
        j.before = steps(p)
        if not p["clean"]:
            if known:                   # (its printing still counts)
                row = core.row_from_events(j, events(p))
                row.equations = [e for e in row.equations
                                 if core.END in e.counts]
                learner.learn(row)
            continue
        c = learner.plan(j)
        c.layer1(p["layer1"])
        printing = c.left(p["layer1"], 0) if known else None
        c = learner.plan(j)
        ready = c.left(0.) - printing if known else c.left(0., said=0.)
        if not known:                   # (its moves aren't on record)
            ready += 17.7
        miss["preparation"].append((ready - p["layer1"]) / 60)
        miss["today preparation"].append((p["today"] - p["layer1"]) / 60)
        if p.get("scored"):
            miss["whole"].append((c.left(0.) - p["total_left"]) / 60)
            miss["today whole"].append(
                (p["today"] + printing - p["total_left"]) / 60)
        learner.learn(core.row_from_events(
            j, events(p) if known else events(p, False)))
    return miss


def average(misses):
    return statistics.mean(abs(m) for m in misses)


if __name__ == "__main__":
    result = replay()
    for q in CHECKS:
        print(f"{q:9} {average(result[q]):.3f} min (trial {TRIAL[q]:.2f}), "
              f"bias {statistics.mean(result[q]):+.2f}, {len(result[q])}")
    for title, start, steps in (
            ("nothing known at first", None, before),
            ("Pushraker's figures to begin with", START, before),
            ("all of it one step", None, lambda p: [])):
        print(f"At the job's start, {title}:")
        for name, misses in replay_start(start, steps).items():
            print(f"  {name:18} {average(misses):.3f} min, middle "
                  f"{statistics.median(map(abs, misses)):.2f}, "
                  f"bias {statistics.mean(misses):+.2f}, {len(misses)}")
