# MinutesLeft

MinutesLeft began as [klipper_estimator](https://github.com/Annex-Engineering/klipper_estimator)
by Lasse Dalegaard. Its maths of Klipper's moves lives on here, in Python. The rest is different: klipper_estimator is a program that
says how long the moves of a G-code file take. MinutesLeft is a library that
says **how much time a running print has left**, and it learns from the
printer's own past prints what the moves don't tell: calibrations, heating,
tool changes, the end macro. The Rust program stays in
its own repository.

- Pure Python, 3.9 or later. No other packages.
- Made for the small computers inside printers: it reads a file once, a piece
  at a time, and can be stopped at any moment.
- It opens no network connection, starts no threads and writes one small file.

## How it works

1. **Moves.** Before a print, the G-code is read once. The result is a table
   of about 200 points (820 bytes): the time of the moves against the place in
   the file.
2. **Steps.** Everything else the printer does is a step: a name, a count and,
   afterwards, how long it took. The library doesn't know what a step is. A
   calibration that the file asks for once per tool is a step that comes four
   times. A bed mesh is a step with as many units as it has points. A start
   macro that hides everything is one step.
3. **Learning.** After each print, a small regression works out what each step
   takes per unit on this printer. One odd print doesn't move it. A print
   counts half after 15 more prints. Pauses are left out, with the heating
   after them.
4. **Countdown.** During the print, one lookup gives the seconds left. It
   learns nothing and reads nothing.

## Example

```python
import minutesleft as m
from minutesleft import klipper

learner = m.Learner.load("times.json")          # never fails

# Before the print, away from anything that mustn't wait. `settings` is
# Klipper's configfile.settings; `stop` returns True when time is up.
job, _ = klipper.read_job("part.gcode", settings, stop)
job.set_count("SM_PRINT_FLOW_CALIBRATE", 1)     # the user chose one tool
countdown = learner.plan(job)
countdown.source                                # "motion", "marks", "slicer"

# During it. `elapsed`: seconds since the job began, without pauses.
left = countdown.left(elapsed, file_position)
done = countdown.percent(elapsed, left)

# After it: what happened, as tuples
row = m.row_from_events(job, [
    (0.0, "start"), (0.5, "position", 9106), (35.2, "position", 9183),
    (250.0, "layer1"), (900.0, "pause"), (1100.0, "continue"),
    (4100.0, "finish")])
if learner.learn(row):
    learner.save("times.json")                  # may raise OSError
```

[docs/readers.md](docs/readers.md) lists the events and says how to write a
reader for another kind of printer.

## How accurate

Measured on one printer, a Snapmaker U1, on 137 prints of 126 files. They were replayed in date order: each was
predicted only from those before it. Average miss, in minutes:

| | layer 1 | 25 % | 50 % | 75 % | 90 % |
|---|---|---|---|---|---|
| MinutesLeft | 0.36 | 0.28 | 0.22 | 0.15 | 0.06 |
| the trial it is made from | 0.40 | 0.32 | 0.25 | 0.16 | 0.10 |
| the slicer's own marks (M73) | 3.0 | 2.5 | 1.9 | 1.4 | 0.9 |

(90 %: 28 prints.) Prints with a pause after layer 1 weren't scored.

At the start of the job the preparation counts too. There the average miss is
about 0.9 minutes, most of it preparation:

| | preparation, 119 prints | whole job, 117 prints |
|---|---|---|
| steps counted, nothing known at first | 0.77 | 0.96 |
| steps counted, with Pushraker's figures to begin with | 0.67 | 0.86 |
| Pushraker's way (December 2026) | 0.76 | 0.92 |
| all of it as one step | 1.66 | 1.83 |

So counting the steps matters. The difference from Pushraker's way is within
chance. Only the bed mesh and the number of flow calibrations are on record
for these prints. The other steps in the files (cleaning the nozzle, say)
weren't, so this table doesn't show what a full list of steps gives.

`python3 tests/replay.py` works such figures out. The recorded prints aren't in
this repository: without a file `tests/data/replay.json` of your own, made
by `tools/make_replay.py`, that test is skipped. A few of the constants were
chosen on the same prints. Expect a little less on new ones.

The time of the moves is within 0.01 % of klipper_estimator's in the tests.

## What it costs

| | 9.5 MB file | 76 MB file |
|---|---|---|
| moves worked out, on a server | 2 s | 11 to 22 s |
| memory at most, Python 3.12 | 14.6 MB | 14.7 MB |
| memory at most, Python 3.13 | 16.7 MB | 16.9 MB |

About 11 MB of that is Python itself, before it does anything. The library
and the scan add 2 MB to a program that already uses `re`, `typing` and
`json`. A printer's computer is many times slower. The slicer's marks alone
take about 1 s for 76 MB.

## Limits

- Klipper is the only reader so far. For other printers the core is ready,
  and was tested with made-up data only.
- A file can ask for steps that the printer then skips, because the user
  turned them off. The file doesn't show that: the host must (`set_count`).
- After the first layer, only tool changes and each tool's first use are
  counted. What macros cost at every layer isn't.
- An adaptive mesh on a round bed, and the sweeps of eddy-current probes, are
  counted as one unit.
- Limits of deltas and other special kinematics aren't modelled.
- Learning from logs works with the Snapmaker U1's klippy.log. Stock
  Klipper's lines have no time of day.

## Tests

`python3 -m unittest discover -s tests -t .`

## Licence

GPL-3.0-or-later: see [LICENSE](LICENSE).

The planner in `src/minutesleft/klipper/motion.py` is derived from
klipper_estimator: MIT License, Copyright (c) 2022 Lasse Dalegaard. Its
licence is in [LICENSE-klipper_estimator.txt](LICENSE-klipper_estimator.txt)
and must stay with that code.

How many points an adaptive mesh has (`klipper/mesh.py`) follows Klipper's
documentation. Klipper's own `bed_mesh.py` (GPL-3.0) was read before it was
written; no code was copied.
