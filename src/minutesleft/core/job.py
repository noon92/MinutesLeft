# SPDX-License-Identifier: GPL-3.0-or-later
"""A print before it runs: its steps and its moves."""

from typing import Dict, Iterable, List, NamedTuple, Optional, Tuple

from .table import Table

# Where the times of the moves come from. What is learned about one says
# nothing about another: a slicer's own times already hold some of the steps.
MOTION = "motion"           # worked out from the G-code and the limits
MARKS = "marks"             # the slicer's minutes left in the file (M73 R)
SLICER = "slicer"           # the slicer's one estimate for the whole print
PRINTER = "printer"         # the printer's own time left
SOURCES = (MOTION, MARKS, SLICER, PRINTER)

TOOL_CHANGE = "tool_change"
FIRST_USE = "first_use"     # a tool's first use in this print
END = "end"                 # after the last move: the end macro


class Step(NamedTuple):
    """Something the printer does that isn't printing. The name is any text:
    the core compares names and knows none of them."""
    name: str
    count: float = 1.           # units of work; 1: not known
    at: Optional[int] = None    # the byte in the file where it is asked for


class Job:
    """What is known of a print before it starts.

    before      the steps before the first layer, in order
    before_s    seconds of moves among them
    moves       time against the place in the file, from the first layer on
                (None: the printer or the slicer says how long is left)
    later       (byte, step) for each step after the first layer began
    estimate    seconds the slicer or the printer gives for the whole print
                (only used without `moves`)
    """

    __slots__ = ("source", "before", "before_s", "moves", "later",
                 "estimate")

    def __init__(self, source: str, before: Iterable[Step] = (),
                 before_s: float = 0., moves: Optional[Table] = None,
                 later: Iterable[Tuple[int, Step]] = (),
                 estimate: Optional[float] = None) -> None:
        if source not in SOURCES:
            raise ValueError(f"unknown source: {source!r}")
        self.source = source
        self.before: List[Step] = list(before)
        self.before_s = max(0., before_s)
        self.moves = moves
        self.later: List[Tuple[int, Step]] = sorted(
            later, key=lambda x: x[0])
        self.estimate = estimate

    def set_count(self, name: str, count: float) -> None:
        """For a host that knows better than the file: a calibration that
        the file asks for and the user turned off is 0; one of four tools
        calibrated is 1. A name that isn't in the list is added."""
        mine = [i for i, s in enumerate(self.before) if s.name == name]
        if not mine:
            if count > 0:
                self.before.append(Step(name, count))
            return
        for i in mine:
            s = self.before[i]
            self.before[i] = Step(s.name, count / len(mine), s.at)

    def counts_before(self) -> Dict[str, float]:
        return total(self.before)

    def counts_later(self) -> Dict[str, float]:
        return total(s for _, s in self.later)


def total(steps: Iterable[Step]) -> Dict[str, float]:
    out: Dict[str, float] = {}
    for s in steps:
        out[s.name] = out.get(s.name, 0.) + s.count
    return out
