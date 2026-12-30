# Writing a reader

A reader turns one kind of printer into what the core understands. It does
two things: before a print it makes a `Job`; after it, a list of events. The
core then learns and predicts. It never needs to know the printer.

`minutesleft.klipper` is the only reader so far. The two other levels below
are ready in the core and tested with made-up data.

## Which level

| Level | What the printer gives | `Job` | Meant for |
|---|---|---|---|
| full | the G-code and its limits | `MOTION`, a table from the maths of the moves, steps | Klipper |
| middle | the file, with the slicer's times | `MARKS`, `Table.from_marks(...)`, steps | Bambu |
| basic | its own time left | `PRINTER`, no table, steps if it names any | Centauri, Anycubic, Prusa |

`SLICER` is the last resort: one estimate for the whole print.

What is learned about one source isn't used for another. A slicer's times
already hold some of the steps, and the maths of the moves holds none.

## Before the print: a Job

```python
Job(source, before=[Step(name, count, at), ...], before_s=0.0,
    moves=Table(...), later=[(byte, Step(name, count)), ...], estimate=None)
```

- **Name.** Any text that is the same from print to print. Use the printer's
  own word: the G-code command, or the stage it reports. Never put a file
  name or a tool number in it.
- **Count.** Units of work, when they can be known: points of a mesh. A
  calibration done once per tool is that many steps with the same name.
  1 when nothing is known.
- **at.** The byte in the file where the step is asked for. Leave it out when
  there is none.
- **Don't try to list what the printer can do.** A name nobody has seen is
  fine. It counts as 0 s in its first print, and is learned from then on.
  `countdown.unknown` lists such names.
- **What the user turned off** must not be counted. The file may ask for a
  calibration all the same: use `job.set_count(name, n)`.
- `later` holds the steps after the first layer began: `TOOL_CHANGE`,
  `FIRST_USE`. The end of the print is added by itself.
- `before_s`: seconds of moves before the first layer, when they are known.

Reading a file must never hold a printer up. Read a piece at a time, ask
"should I stop?" at each, and have something simpler to fall back on.

## During the print: a Countdown

`learner.plan(job)` gives it. Tell it what happens, and ask.

- `left(elapsed, position)` for the full and middle levels.
- `left(elapsed, said=seconds)` for the basic one: the printer's own number,
  corrected by how far off it usually is.
- `begin(name, elapsed)`, `finish(name, elapsed)`: a step before the first
  layer. Not needed when `position` is given.
- `layer1(elapsed)`: the first layer began. Not needed when `position` is
  given.

`elapsed` is the time since the job began, **without pauses**.

## After it: events

Tuples in order of time: `(seconds, kind)` or `(seconds, kind, value)`. Use
a clock that isn't set while printing (`time.monotonic()`). When it goes back
by more than 2 s, the print teaches nothing.

| Kind | Value | Meaning |
|---|---|---|
| `start` | | the job began |
| `position` | byte | the place in the file, each time it changes, before the first layer |
| `begin`, `end` | name | a step began, ended |
| `layer1` | | the first layer began |
| `pause` | | a pause, a fault, or a wait for a person |
| `continue` | | printing **really** goes on: heated and primed again |
| `said` | seconds | the printer's own time left; now and then is enough |
| `finish` | | the print ended by itself |
| `cancel` | | it didn't |

`row_from_events(job, events)` gives the row to learn, or None.

- **Steps are timed in one of three ways.** By `begin` and `end`. By
  `position`: a Klipper printer's place in the file stands still at the line
  that takes long, so every step is timed without knowing any. Or not at all:
  the regression then works it out from many prints.
- **A pause without `continue`** makes that part of the print useless. The
  reader must find the moment when printing goes on. Resuming heats and
  primes first, and that time must not be learned.
- **A step that a pause falls into** is dropped.
- **A cancelled print** still teaches its preparation.

## Learning

```python
learner.learn(row)          # between prints only
learner.save(path)          # one small file per printer
```

One `Learner` and one file per printer. `Learner(start={name: seconds})`
gives figures to begin with, where the maker's or your own are known:
seconds per unit. `"(rest)"` is what the preparation takes besides its steps.

## Checks for a new reader

- A cut-off file, a file without layers, text that isn't UTF-8, one endless
  line, and being stopped in the middle.
- A pause during a step, and a pause that never ends.
- Real prints, replayed in date order (`tests/replay.py` shows how), against
  the simplest rule you know. If it isn't better, keep the simple rule.
