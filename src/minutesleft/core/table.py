# SPDX-License-Identifier: GPL-3.0-or-later
"""Time against the place in the file: about 200 points, 4 bytes each."""

import sys
from array import array
from bisect import bisect_right
from typing import Iterable, Sequence, Tuple

POINTS = 200
_TYPE = "I" if array("I").itemsize == 4 else "L"
_MOST = 2 ** 32 - 1             # ms: 49 days


class Table:
    """Seconds since the first layer began, at evenly spaced places between
    the byte where it begins and the byte where the print ends."""

    __slots__ = ("start", "end", "_ms")

    def __init__(self, start: int, end: int, seconds: Iterable[float]) -> None:
        self.start = max(0, int(start))
        self.end = max(self.start + 1, int(end))
        self._ms = array(_TYPE)
        most = 0
        for s in seconds:       # (never falls: time doesn't run backwards)
            most = max(most, min(_MOST, int(s * 1000 + .5)))
            self._ms.append(most)
        if len(self._ms) < 2:
            raise ValueError("a table needs two points at least")

    @classmethod
    def from_marks(cls, start: int, end: int,
                   marks: Sequence[Tuple[int, float]],
                   points: int = POINTS) -> "Table":
        """From (byte, seconds left) pairs, such as a slicer's M73 marks."""
        marks = sorted(marks)
        if not marks:
            raise ValueError("no marks")
        end = max(start + 1, end)
        at = [m[0] for m in marks]

        def left(place: float) -> float:
            i = bisect_right(at, place)
            if i == 0:
                return marks[0][1]
            a, x = marks[i - 1]
            b, y = marks[i] if i < len(marks) else (end, 0.)
            if b <= a:
                return y
            return x + (y - x) * min(1., (place - a) / (b - a))
        first = left(start)
        return cls(start, end, (max(0., first - left(
            start + (end - start) * i / points)) for i in range(points + 1)))

    @property
    def total(self) -> float:
        return self._ms[-1] / 1000

    def __len__(self) -> int:
        return len(self._ms)

    def __getitem__(self, i: int) -> float:
        return self._ms[i] / 1000

    def at(self, position: float) -> float:
        """Seconds of printing that lie before this byte."""
        n = len(self._ms) - 1
        x = (position - self.start) * n / (self.end - self.start)
        if x <= 0:
            return self._ms[0] / 1000
        if x >= n:
            return self._ms[n] / 1000
        i = int(x)
        a = self._ms[i]
        return (a + (self._ms[i + 1] - a) * (x - i)) / 1000

    def pack(self) -> bytes:
        """Under 1 KB: 16 bytes, then 4 a point, little-endian."""
        ms = array(_TYPE, self._ms)
        if sys.byteorder == "big":
            ms.byteswap()
        return self.start.to_bytes(8, "little") \
            + self.end.to_bytes(8, "little") + ms.tobytes()

    @classmethod
    def unpack(cls, data: bytes) -> "Table":
        if len(data) < 24 or len(data) % 4:
            raise ValueError("not a table")
        ms = array(_TYPE)
        ms.frombytes(data[16:])
        if sys.byteorder == "big":
            ms.byteswap()
        return cls(int.from_bytes(data[:8], "little"),
                   int.from_bytes(data[8:16], "little"),
                   (m / 1000 for m in ms))
