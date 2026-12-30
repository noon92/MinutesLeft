# SPDX-License-Identifier: GPL-3.0-or-later
"""The countdown during a print. Everything heavy is done when it is made:
after that it looks up two numbers, reads no file and learns nothing."""

from array import array
from typing import List, Optional, Sequence, Tuple

from .job import MOTION
from .table import Table


class Countdown:
    """Seconds left and percent done.

    `elapsed` is always the seconds since the print job began, without its
    pauses. `source` says where the times of the moves come from; `unknown`
    lists the steps this printer hasn't been seen doing (counted as 0 s).
    """

    __slots__ = ("source", "unknown", "printing", "_names", "_at", "_after",
                 "_took", "_now", "_since", "_rest", "_left", "_start",
                 "_width", "_off", "_off_start", "_off_hour",
                 "_estimate", "_printed_at")

    def __init__(self, source: str = MOTION,
                 before: Sequence[Tuple[str, float, Optional[int]]] = (),
                 rest: float = 0., *, unknown: Sequence[str] = (),
                 moves: Optional[Table] = None,
                 later: Sequence[Tuple[int, float]] = (), end: float = 0.,
                 estimate: Optional[float] = None,
                 off: float = 0., off_start: float = 0.,
                 off_hour: float = 0.) -> None:
        self.source = source
        self.unknown = tuple(unknown)
        self.printing = False
        # Before the first layer: what each step takes, and all after it
        self._names = tuple(n for n, _, _ in before)
        self._at = tuple(a for _, _, a in before)
        self._took = array("d", [s for _, s, _ in before])
        after, rev = 0., []
        for s in reversed(self._took):
            rev.append(after)
            after += s
        self._after = array("d", reversed(rev))
        self._rest = rest           # in none of them: goes first
        self._now = -1              # the step that runs; -1: none yet
        self._since = 0.            # ...and `elapsed` when it began
        self._printed_at = 0.
        self._off, self._off_start, self._off_hour = off, off_start, off_hour
        self._estimate = estimate
        self._start, self._width = 0, 1.
        self._left: Optional["array[float]"] = None
        if moves is not None:
            self._start = moves.start
            self._width = (moves.end - moves.start) / (len(moves) - 1)
            self._left = self._table(moves, sorted(later), end)

    @staticmethod
    def _table(moves: Table, later: List[Tuple[int, float]], end: float
               ) -> "array[float]":
        """Seconds left at each point: moves, steps still to come, end."""
        n = len(moves)
        width = (moves.end - moves.start) / (n - 1)
        out, i, steps = array("f", bytes(4 * n)), len(later) - 1, end
        for k in range(n - 1, -1, -1):
            place = moves.start + width * k
            while i >= 0 and later[i][0] > place:
                steps += later[i][1]
                i -= 1
            out[k] = moves.total - moves[k] + steps
        return out

    # ---- what the host tells it -----------------------------------------

    def begin(self, name: str, elapsed: float) -> None:
        """A named step began."""
        for i in range(self._now + 1, len(self._names)):
            if self._names[i] == name:
                self._now, self._since = i, elapsed
                return

    def finish(self, name: str, elapsed: float) -> None:
        """...and ended."""
        i = self._now
        if 0 <= i < len(self._names) and self._names[i] == name:
            # (as if it had begun long ago: nothing of it is left)
            self._since = elapsed - self._took[i]

    def layer1(self, elapsed: float) -> None:
        """The first layer began."""
        if not self.printing:
            self.printing, self._printed_at = True, elapsed

    # ---- what it answers ------------------------------------------------

    def left(self, elapsed: float, position: Optional[int] = None,
             said: Optional[float] = None) -> Optional[float]:
        """Seconds left. `position`: the byte of the file being printed.
        `said`: the seconds left by the printer's own count, or by the
        slicer's last mark. None: there is nothing to go by."""
        if not self.printing and position is not None \
                and self._left is not None and position > self._start:
            self.layer1(elapsed)
        before = 0. if self.printing else self._before(elapsed, position)
        table = self._left
        if table is not None:
            if position is None or not self.printing:
                if not self.printing:
                    return before + table[0]
                # (no place in the file: by the clock)
                return max(0., table[0] - max(0., elapsed - self._printed_at))
            n = len(table) - 1
            x = (position - self._start) / self._width
            if x <= 0:
                return table[0]
            if x >= n:
                return table[n]
            i = int(x)
            return table[i] + (table[i + 1] - table[i]) * (x - i)
        if said is None:
            if self._estimate is None:
                return None
            said = max(0., self._estimate - (
                max(0., elapsed - self._printed_at) if self.printing else 0.))
        off = self._off if self.printing else self._off_start
        return before + max(0., said + off + self._off_hour * said / 3600)

    def percent(self, elapsed: float, left: Optional[float]
                ) -> Optional[float]:
        """The share of the print's time that has passed, 0 to 100."""
        if left is None:
            return None
        elapsed = max(0., elapsed)
        whole = elapsed + left
        return 100. * elapsed / whole if whole > 0 else 100.

    def _before(self, elapsed: float, position: Optional[int]) -> float:
        n = len(self._names)
        if position is not None:
            while self._now + 1 < n:            # (each step passed once)
                at = self._at[self._now + 1]
                if at is None or position < at:
                    break
                self._now += 1
                self._since = elapsed
        if elapsed < self._since:               # (the clock went back)
            self._since = max(0., elapsed)
        i = self._now
        if i >= 0 and position is not None and self._at[i] is not None \
                and position > self._at[i]:
            return self._after[i]               # (that line is done)
        if i < 0:
            return max(0., self._rest + (self._took[0] + self._after[0]
                                         if n else 0.) - max(0., elapsed))
        return self._after[i] + max(
            0., self._took[i] - max(0., elapsed - self._since))


