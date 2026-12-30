# SPDX-License-Identifier: GPL-3.0-or-later
"""What this printer's past prints taught: seconds per unit of each step.

Used between prints only. Each finished print adds one row; the newest KEEP
rows are kept, and a row counts half after HALF more prints."""

import json
import math
import os
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .fit import CLOSE, Equation, fit
from .job import END, MOTION, PRINTER, SLICER, Job
from .live import Countdown

KEEP = 60                   # prints: by then one counts for a sixteenth
HALF = 15.
MOST_NAMES = 64             # steps with different names
MOST_BYTES = 64 * 1024      # of the state file
NAME_LENGTH = 48
VERSION = 1
LONGEST = 40 * 86400.       # s: anything longer isn't a time

ROUGH = 10.                 # s: how much a preparation varies by itself
REST = "(rest)"             # before the first layer, in no named step
SAID = "(said)"             # what "seconds left" was off by, always...
SAID_START = "(said_start)" # ...before the first layer began...
SAID_HOUR = "(said_hour)"   # ...and for each hour of it


def key(name: str, source: str) -> str:
    """The name under which a step after the first layer is learned."""
    return name if source == MOTION else f"{name}@{source}"


def _near(e: Equation) -> float:
    """What a printer does between the steps, and what it says itself, vary
    more than a step or the printing."""
    return ROUGH if any(n.startswith("(") for n in e.counts) else CLOSE


class Row:
    """What one finished print teaches."""

    __slots__ = ("equations",)

    def __init__(self, equations: Sequence[Equation] = ()) -> None:
        self.equations = list(equations)

    def add(self, counts: Mapping[str, float], seconds: float,
            weight: float = 1.) -> None:
        counts = {str(n)[:NAME_LENGTH]: round(float(c), 4)
                  for n, c in counts.items() if c}
        if counts and all(map(math.isfinite, counts.values())) \
                and abs(seconds) < LONGEST and weight > 0:
            self.equations.append(
                Equation(counts, round(seconds, 2), round(weight, 4)))

    def __bool__(self) -> bool:
        return bool(self.equations)


class Learner:
    def __init__(self, start: Optional[Mapping[str, float]] = None,
                 half: float = HALF) -> None:
        # `start`: seconds per unit to begin with, where the host knows some
        self.start: Dict[str, float] = dict(start or {})
        self.half = half
        self.rows: List[Row] = []
        self.seconds: Dict[str, float] = dict(self.start)
        self.problem = ""       # why the state file wasn't used

    # ---- learning -------------------------------------------------------

    def learn(self, row: Optional[Row]) -> bool:
        if not row:
            return False
        self.rows = self.rows[-(KEEP - 1):] + [row]
        self._limit_names()
        self.refit()
        return True

    def _limit_names(self) -> None:
        """The names seen last stay."""
        keep: Dict[str, None] = {}
        for row in reversed(self.rows):
            for e in row.equations:
                for n in e.counts:
                    if len(keep) < MOST_NAMES:
                        keep.setdefault(n)
        for row in self.rows:
            row.equations = [e for e in row.equations
                             if all(n in keep for n in e.counts)]
        self.rows = [r for r in self.rows if r]

    def refit(self) -> None:
        n = len(self.rows)
        self.seconds = {**self.start, **fit(
            [e._replace(weight=e.weight * .5 ** ((n - 1 - i) / self.half),
                        near=_near(e))
             for i, row in enumerate(self.rows) for e in row.equations],
            self.start,
            [f"{s}@{x}" for s in (SAID, SAID_START, SAID_HOUR)
             for x in (PRINTER, SLICER)])}

    # ---- predicting -----------------------------------------------------

    def plan(self, job: Job) -> Countdown:
        """The countdown for a print that is about to start."""
        s, src = self.seconds, job.source
        unknown = sorted({n for n in job.counts_before() if n not in s}
                         | {n for n in job.counts_later()
                            if job.moves is not None
                            and key(n, src) not in s})
        before = [(st.name, st.count * s.get(st.name, 0.), st.at)
                  for st in job.before]
        rest = s.get(REST, 0.) + job.before_s
        if job.moves is None:
            return Countdown(src, before, rest, unknown=unknown,
                             estimate=job.estimate,
                             off=s.get(key(SAID, src), 0.),
                             off_start=s.get(key(SAID_START, src),
                                             s.get(key(SAID, src), 0.)),
                             off_hour=s.get(key(SAID_HOUR, src), 0.))
        return Countdown(
            src, before, rest, unknown=unknown, moves=job.moves,
            later=[(at, st.count * s.get(key(st.name, src), 0.))
                   for at, st in job.later],
            end=s.get(key(END, src), 0.))

    # ---- the state file -------------------------------------------------

    def dump(self) -> str:
        """The state as text, never above MOST_BYTES."""
        while True:
            names: Dict[str, int] = {}
            rows = [[[[x for n, c in e.counts.items() for x in
                       (names.setdefault(n, len(names)), c)],
                      e.seconds, e.weight] for e in r.equations]
                    for r in self.rows]
            text = json.dumps({"v": VERSION, "names": list(names),
                               "rows": rows}, separators=(",", ":"))
            if len(text) <= MOST_BYTES or not self.rows:
                return text
            self.rows = self.rows[max(1, len(self.rows) // 8):]

    def save(self, path: str) -> None:
        """Whole or not at all. Raises OSError; the host decides whether
        the disk has room."""
        part = f"{path}.part"
        try:
            with open(part, "w", encoding="ascii") as f:
                f.write(self.dump())
                f.flush()
                os.fsync(f.fileno())
            os.replace(part, path)
        except OSError:
            try:
                os.unlink(part)
            except OSError:
                pass
            raise

    @classmethod
    def load(cls, path: str, start: Optional[Mapping[str, float]] = None,
             half: float = HALF) -> "Learner":
        """Never raises: a file that is missing, damaged or of another
        version is as good as none (`problem` says which), and is learned
        again. Rows that make no sense are left out."""
        me = cls(start, half)
        try:
            with open(path, "rb") as f:
                data = f.read(MOST_BYTES + 1)
            if len(data) > MOST_BYTES:
                raise ValueError("too large")
            me.rows = _rows(json.loads(data.decode("utf-8")))
        except FileNotFoundError:
            return me
        except (OSError, ValueError, TypeError, KeyError, IndexError,
                AttributeError, RecursionError) as e:
            me.problem = f"{type(e).__name__}: {e}"
            return me
        me._limit_names()
        me.refit()
        return me


def _rows(data: Dict[str, Any]) -> List[Row]:
    if data.get("v") != VERSION:
        raise ValueError(f"version {data.get('v')!r}, not {VERSION}")
    names = [str(n) for n in data["names"]]
    out: List[Row] = []
    for raw in data["rows"][-KEEP:]:
        row = Row()
        try:
            for flat, seconds, weight in raw:
                pairs: List[Tuple[int, float]] = list(
                    zip(flat[::2], flat[1::2]))
                if any(not 0 <= i < len(names) for i, _ in pairs):
                    raise ValueError("no such name")
                row.add({names[i]: float(c) for i, c in pairs},
                        float(seconds), float(weight))
        except (ValueError, TypeError):
            continue
        if row:
            out.append(row)
    return out
