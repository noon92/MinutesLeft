# SPDX-License-Identifier: GPL-3.0-or-later
"""From what happened during a print to what it teaches."""

from bisect import bisect_left
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .job import END, SLICER, Job, Step
from .learn import REST, SAID, SAID_HOUR, SAID_START, Row, key

# An event is a tuple: (seconds, kind) or (seconds, kind, value). The seconds
# are of any clock that only goes forward. Kinds:
START = "start"             # the print job began
POSITION = "position"       # value: the byte of the file being run
LAYER1 = "layer1"           # the first layer began
BEGIN = "begin"             # value: a step's name
DONE = "end"                # value: a step's name
PAUSE = "pause"             # the print paused, or waits for a person
CONTINUE = "continue"       # it really goes on: heated and primed again
SAYS = "said"               # value: seconds left, by the printer or slicer
FINISH = "finish"           # the print ended by itself
CANCEL = "cancel"           # ...or didn't

SAMPLES = 8                 # of the printer's own time left, a print
CLOCK = 2.                  # s: further back than this, the clock was set

Span = Tuple[float, float]


def _merge(spans: Iterable[Span]) -> List[Span]:
    out: List[Span] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(b, out[-1][1]))
        else:
            out.append((a, b))
    return out


def _within(spans: Sequence[Span], a: float, b: float) -> float:
    """How much of a..b the spans cover."""
    return sum(max(0., min(b, y) - max(a, x)) for x, y in spans)


class _Seen:
    """The events of one print, sorted out."""

    def __init__(self, events: Iterable[Sequence[Any]]) -> None:
        self.start: Optional[float] = None
        self.layer1: Optional[float] = None
        self.finish: Optional[float] = None
        self.last = 0.
        self.gaps: List[Span] = []
        self.open_gap: Optional[float] = None   # a pause without an end
        self.steps: List[Tuple[str, float, float]] = []
        self.said: List[Tuple[float, float]] = []
        self.places: List[Tuple[float, int]] = []
        self.sound = True                       # the clock can be trusted
        running: Dict[str, float] = {}
        now: Optional[float] = None
        for e in events:
            t, kind = float(e[0]), e[1]
            value = e[2] if len(e) > 2 else None
            if now is not None and t < now:
                if now - t > CLOCK:
                    self.sound = False
                t = now
            now = t
            if self.finish is not None:
                break
            if kind == START:
                self.start = t
            elif kind == LAYER1:
                self.layer1 = t if self.layer1 is None else self.layer1
            elif kind == PAUSE:
                self.open_gap = t if self.open_gap is None else self.open_gap
            elif kind == CONTINUE and self.open_gap is not None:
                self.gaps.append((self.open_gap, t))
                self.open_gap = None
            elif kind == BEGIN:
                running[str(value)] = t
            elif kind == DONE and str(value) in running:
                self.steps.append((str(value), running.pop(str(value)), t))
            elif kind == SAYS:
                self.said.append((t, float(value)))
            elif kind == POSITION:
                self.places.append((t, int(value)))
            elif kind == FINISH:
                self.finish = t
            elif kind == CANCEL:
                break
        self.last = now or 0.


def _by_place(steps: Sequence[Step], places: Sequence[Tuple[float, int]],
              until: float) -> List[Tuple[Step, float, float]]:
    """When each step ran, by the place in the file: a line that takes long
    is where the printer's position stands still."""
    out, reached, first = [], [], 0
    best = -1
    for t, p in places:         # (only the way forward)
        if t > until:
            break
        if p > best:
            best = p
            reached.append((p, t))
    at = [p for p, _ in reached]
    for s in steps:
        if s.at is None:
            continue
        i = bisect_left(at, s.at, first)
        if i >= len(at):
            break
        began = reached[i][1]
        if at[i] > s.at:                # (over before anybody looked)
            out.append((s, began, began))
        elif i + 1 < len(at):
            out.append((s, began, reached[i + 1][1]))
        else:
            out.append((s, began, until))
        first = i
    return out


def row_from_events(job: Job, events: Iterable[Sequence[Any]]
                    ) -> Optional[Row]:
    """What this print teaches; None: nothing that can be trusted.

    A pause is left out from its beginning until printing really goes on,
    and so is every step it touches. A print that was cancelled still
    teaches how long its preparation took."""
    seen = _Seen(events)
    if not seen.sound or seen.start is None:
        return None
    layer1 = seen.layer1
    if layer1 is None and job.moves is not None:
        layer1 = next((t for t, p in seen.places
                       if p > job.moves.start), None)
    if layer1 is None or layer1 < seen.start:
        return None
    gaps = list(seen.gaps)
    if seen.open_gap is not None:       # (never went on, as far as seen)
        gaps.append((seen.open_gap, seen.finish or seen.last))
    gaps = _merge(gaps)
    row = Row()

    # Before the first layer
    asked, said_names = job.counts_before(), {n for n, _, _ in seen.steps}
    timed: List[Tuple[str, float, float, float]] = []
    for n, a, b in seen.steps:
        if b <= layer1 + 1. and n in asked:
            timed.append((n, 0., a, b))
    for s, a, b in _by_place(job.before, seen.places, layer1):
        if s.name not in said_names:
            timed.append((s.name, s.count, a, b))
    if seen.open_gap is None or seen.open_gap >= layer1:
        _section(row, asked, timed, gaps, seen.start, layer1,
                 job.before_s, REST, lambda n: n)

    # From the first layer on
    if seen.finish is None or seen.open_gap is not None:
        return row or None
    finish = seen.finish
    if job.moves is not None:
        # (how long a tool change itself took isn't used: it also costs time
        # around it, the slowing down and the way there. All together, over
        # many prints, tell that. Only what a pause touched is taken out.)
        later = job.counts_later()
        after = [(n, 1., a, b) for n, a, b in seen.steps
                 if a >= layer1 and n in later and _touched(gaps, a, b)]
        _section(row, later, after, gaps, layer1, finish,
                 job.moves.total, END, lambda n: key(n, job.source))
        return row or None
    said = seen.said
    if not said and job.source == SLICER and job.estimate:
        said = [(layer1, job.estimate)]
    early = [s for s in said if s[0] < layer1][:1]
    late = [s for s in said if s[0] >= layer1]
    if len(late) > SAMPLES:
        late = [late[i * (len(late) - 1) // (SAMPLES - 1)]
                for i in range(SAMPLES)]
    hour = key(SAID_HOUR, job.source)
    for some, name in ((early, SAID_START), (late, SAID)):
        for t, v in some:
            t = max(t, layer1)
            real = finish - t - _within(gaps, t, finish)
            row.add({key(name, job.source): 1., hour: v / 3600},
                    real - v, 1 / len(some))
    return row or None


def _section(row: Row, asked: Dict[str, float],
             timed: Sequence[Tuple[str, float, float, float]],
             gaps: Sequence[Span], begin: float, end: float, moves: float,
             rest: str, named: Any) -> None:
    """One part of the print: an equation for each step that was timed, and
    one for what is left over. A count of 0 in `timed`: all of that name
    that the job asks for, together."""
    counts, took, lost = {}, {}, []
    shared = {n for n, c, _, _ in timed if not c}
    hit = {n for n, _, a, b in timed if n in shared and _touched(gaps, a, b)}
    for n, c, a, b in timed:
        if n in hit or _touched(gaps, a, b):
            lost.append((a, b))
            continue
        took[n] = took.get(n, 0.) + b - a
        counts[n] = asked[n] if n in shared else counts.get(n, 0.) + c
    open_ = dict(asked)
    for n, c, _, _ in timed:            # (what was timed, or lost)
        open_[n] = 0. if n in shared else open_.get(n, 0.) - c
    left = {named(n): c for n, c in open_.items() if c > 1e-9}
    for n, c in counts.items():
        row.add({named(n): c}, took[n])
    out = _merge(list(gaps) + lost)
    whole = end - begin - _within(out, begin, end)
    row.add({**left, named(rest): 1.}, whole - moves - sum(took.values()))


def _touched(gaps: Sequence[Span], a: float, b: float) -> bool:
    return any(x < b and y > a for x, y in gaps)

