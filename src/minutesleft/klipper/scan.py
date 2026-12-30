# SPDX-License-Identifier: GPL-3.0-or-later
"""One pass over a G-code file: the time of its moves, its tool changes and
the steps before the first layer. Memory doesn't grow with the file."""

import os
import re
from array import array
from typing import Any, BinaryIO, Callable, Dict, Iterator, List, NamedTuple
from typing import Optional, Tuple, Union

from ..core.job import (FIRST_USE, MARKS, MOTION, SLICER, TOOL_CHANGE, Job,
                        Step)
from ..core.table import POINTS, Table
from . import mesh
from .limits import Limits, Settings, number
from .motion import Motion

PIECE = 64 * 1024           # read at a time; the longest line looked at
PLACES = 4096               # the file is cut into this many for the times
MOST_STEPS = 200            # before the first layer
MOST_MARKS = 20000          # M73
MOST_TOOLS = 64
MESH = "BED_MESH_CALIBRATE"

Stop = Callable[[], Any]

RX_NUMBERS = re.compile(rb"([XYZEFIJKSPTRB])\s*(-?[\d.]+)")
RX_MARK = re.compile(rb"^\s*M73\s[^\n;]*?R\s*(\d+)", re.M)
RX_LAYER1 = re.compile(     # (a slicer's settings in the file name these too)
    rb";\s*(?:LAYER_CHANGE|CHANGE_LAYER|LAYER:\s*[01]|"
    rb"layer num/total_layer_count:\s*1/\d+)\s*$", re.I)
RX_ESTIMATE = re.compile(
    rb"^;\s*(?:estimated printing time(?: \(normal mode\))?\s*=\s*"
    rb"(?P<text>[\ddhms ]+)|.*total estimated time:\s*(?P<bambu>[\ddhms ]+)|"
    rb"TIME:\s*(?P<cura>\d+))", re.M | re.I)
RX_PART = re.compile(rb"(\d+)\s*([dhms])")
_UNIT = {b"d": 86400, b"h": 3600, b"m": 60, b"s": 1}

# Commands that take no time worth learning. Only to keep the list short:
# one that isn't here is a step like any other, learned to take 0 s.
INSTANT = frozenset(
    "G17 G18 G19 G20 G21 M17 M18 M73 M84 M104 M105 M106 M107 M114 M115 M117 "
    "M118 M140 M141 M201 M203 M205 M221 M486 M900 M901 RESPOND "
    "SAVE_GCODE_STATE RESTORE_GCODE_STATE BED_MESH_CLEAR BED_MESH_PROFILE "
    "SKEW_PROFILE ACTIVATE_EXTRUDER".split())
INSTANT_START = ("SET_", "EXCLUDE_OBJECT", "TIMELAPSE_")


class Cancelled(Exception):
    """The host said stop."""


class Scan(NamedTuple):
    job: Job
    moves: int              # how many there are
    layer1_found: bool      # False: taken to be where printing begins
    marks: Optional[Table]  # the slicer's own times (M73), if any
    estimate: Optional[float]


def _lines(f: BinaryIO, stop: Stop) -> Iterator[Tuple[int, List[bytes]]]:
    """(byte where they begin, whole lines without their ends), a piece at a
    time. A line longer than PIECE is given empty: it is no command."""
    at, rest, skip = 0, b"", False
    while True:
        if stop():
            raise Cancelled
        data = f.read(PIECE)
        if not data:
            if rest and not skip:
                yield at, [rest]
            return
        lines = (rest + data).split(b"\n")
        rest = lines.pop()
        if lines:
            size = sum(map(len, lines)) + len(lines)
            if skip:                # (the end of that long line)
                lines[0] = b"\0" * len(lines[0])
                skip = False
            yield at, lines
            at += size
        if len(rest) > PIECE:
            at, rest, skip = at + len(rest), b"", True


def scan(path: str, settings: Optional[Settings] = None,
         stop: Stop = lambda: False) -> Scan:
    """Reads the file once. `settings`: Klipper's. `stop` is asked before
    each 64 KB, a small fraction of a second; when it is true, Cancelled is
    raised. Raises OSError when the file can't be read."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        return _Reader(size, settings or {}).read(f, stop)


class _Reader:
    def __init__(self, size: int, settings: Settings) -> None:
        self.size = max(1, size)
        self.settings = settings
        self.motion = Motion(Limits(settings), PLACES + 1)
        self.absolute = self.absolute_e = True
        self.plane = 17
        self.place = self.at = 0
        self.first_byte: Optional[int] = None
        self.layer1: Optional[int] = None
        self.found = False
        self.last = 0                   # the last move that prints
        self.before: List[Step] = []
        self.later: Dict[str, array] = {}   # name -> how many, by place
        self.tool: Optional[int] = None
        self.used: set = set()
        self.objects = mesh.Box()
        self.marks_at, self.marks = array("Q"), array("L")
        self.estimate: Optional[float] = None

    def read(self, f: BinaryIO, stop: Stop) -> Scan:
        size, motion = self.size, self.motion
        line_, find = self._line, RX_NUMBERS.findall
        move = motion.move
        for at, lines in _lines(f, stop):
            for line in lines:
                here, at = at, at + len(line) + 1
                if line[:3] in (b"G1 ", b"G0 ") and self.absolute:
                    # (nearly every line: kept short)
                    try:
                        p = dict(find(line.partition(b";")[0], 3))
                        if b"F" in p:
                            feed = float(p[b"F"])
                            if feed > 0:
                                motion.feed = feed
                            if len(p) == 1:
                                continue
                        self.place = place = here * PLACES // size
                        e = p.get(b"E")
                        x, y, z = p.get(b"X"), p.get(b"Y"), p.get(b"Z")
                        if e is None:
                            e_ = motion.e
                        elif self.absolute_e:
                            e_ = float(e)
                        else:
                            e_ = motion.e + float(e)
                        if e_ > motion.e and (x or y):
                            self.last = at
                            if self.first_byte is None:
                                self.first_byte = here
                        move(motion.x if x is None else float(x),
                             motion.y if y is None else float(y),
                             motion.z if z is None else float(z), e_, place)
                    except ValueError:
                        pass                    # (a damaged line)
                elif line:
                    self.at, self.place = here, here * PLACES // size
                    try:
                        line_(line, at)
                    except (ValueError, OverflowError):
                        pass
        motion.stop()
        return self._result()

    # ---- the lines that aren't plain moves ------------------------------

    def _line(self, line: bytes, end: int) -> None:
        first = line[:1]
        if first == b";":
            if self.layer1 is None and RX_LAYER1.match(line[:80]):
                self.layer1, self.found = self.at, True
            elif self.estimate is None:
                self.estimate = _estimate(line[:200])
            return
        if first == b"M" and line.startswith(b"M73"):
            m = RX_MARK.match(line)
            if m and len(self.marks) < MOST_MARKS and (
                    not self.marks or self.marks[-1] != int(m[1])):
                self.marks_at.append(self.at)
                self.marks.append(min(int(m[1]), 100_000))
            return
        body = line.partition(b";")[0].strip()
        if not body or body[0] == 0:
            return
        word = body.split(None, 1)[0].upper()
        if word[:1] in b"GMT" and word[1:2].isdigit():
            self._classic(word, body.upper(), end)
        else:
            self._named(word, body)

    def _classic(self, word: bytes, body: bytes, end: int) -> None:
        mo = self.motion
        p = dict(RX_NUMBERS.findall(body, len(word)))
        g = {k: float(v) for k, v in p.items() if len(v) < 40}
        if word in (b"G0", b"G1", b"G2", b"G3"):
            if g.get(b"F", 0.) > 0:
                mo.feed = g[b"F"]
            if self.absolute:
                x, y, z = g.get(b"X", mo.x), g.get(b"Y", mo.y), \
                    g.get(b"Z", mo.z)
            else:
                x, y, z = mo.x + g.get(b"X", 0.), mo.y + g.get(b"Y", 0.), \
                    mo.z + g.get(b"Z", 0.)
            e = mo.e
            if b"E" in g:
                e = g[b"E"] if self.absolute_e and self.absolute \
                    else e + g[b"E"]
            if e > mo.e and (b"X" in g or b"Y" in g or b"I" in g):
                self.last = end
                if self.first_byte is None:
                    self.first_byte = self.at
            if word in (b"G2", b"G3"):
                mo.arc(x, y, z, e, g.get(b"I", 0.), g.get(b"J", 0.),
                       g.get(b"K", 0.), word == b"G2", self.plane,
                       self.place)
            else:
                mo.move(x, y, z, e, self.place)
        elif word == b"G4":
            mo.wait(g.get(b"P", 0.) / 1000 or g.get(b"S", 0.), self.place)
        elif word == b"G10":
            mo.retract(self.place)
        elif word == b"G11":
            mo.unretract(self.place)
        elif word in (b"G17", b"G18", b"G19"):
            self.plane = int(word[1:])
        elif word in (b"G90", b"G91"):
            self.absolute = word == b"G90"
        elif word in (b"M82", b"M83"):
            self.absolute_e = word == b"M82"
        elif word == b"G92":
            mo.x, mo.y, mo.z, mo.e = (
                g.get(k, v) for k, v in ((b"X", mo.x), (b"Y", mo.y),
                                         (b"Z", mo.z), (b"E", mo.e)))
        elif word == b"M204":
            if b"S" in g:
                mo.set_limits(accel=g[b"S"])
            elif b"P" in g and b"T" in g:
                mo.set_limits(accel=min(g[b"P"], g[b"T"]))
        elif word == b"M220":
            rest = body[len(word):]
            mo.speed_factor(g.get(b"S"), b"B" in rest, b"R" in rest)
        elif word == b"M400":
            mo.stop()
        elif word[:1] == b"T" and word[1:].isdigit():
            self._tool(int(word[1:]))
        else:
            self._step(word.decode("ascii", "replace"), body)

    def _named(self, word: bytes, body: bytes) -> None:
        name = word.decode("ascii", "replace")
        if name == "SET_VELOCITY_LIMIT":
            p = mesh.params(_text(body))
            self.motion.set_limits(*(
                number(p[k], -1.) if k in p else None for k in (
                    "VELOCITY", "ACCEL", "SQUARE_CORNER_VELOCITY",
                    "MINIMUM_CRUISE_RATIO", "ACCEL_TO_DECEL")))
        elif name == "SET_RETRACTION":
            self.motion.set_retraction(mesh.params(_text(body)))
        elif name == "SET_PRINT_STATS_INFO":
            layer = mesh.params(_text(body)).get("CURRENT_LAYER")
            if self.layer1 is None and number(layer, 0.) >= 1:
                self.layer1, self.found = self.at, True
        elif name == "EXCLUDE_OBJECT_DEFINE":
            self.objects.add(mesh.corners(_text(body)))
        else:
            self._step(name, body)

    def _tool(self, n: int) -> None:
        if n == self.tool or n >= 1000:     # (T1000: a slicer's sign)
            return
        self.motion.stop()
        self.motion.tool(n)
        if self.tool is not None:
            self._count(TOOL_CHANGE)
        self.tool = n
        if n not in self.used and len(self.used) < MOST_TOOLS:
            self.used.add(n)
            self._count(FIRST_USE)

    def _step(self, name: str, body: bytes) -> None:
        """Any other command. Before the first layer it is a step; after
        it, macros run at every layer and aren't told apart from moves."""
        if name in INSTANT or name.startswith(INSTANT_START):
            return
        self.motion.stop()
        if self.layer1 is None:
            self._count(name, mesh.points(
                _text(body), self.settings.get("bed_mesh"), self.objects)
                if name == MESH else 1)

    def _count(self, name: str, count: int = 1) -> None:
        if self.layer1 is None:
            if len(self.before) < MOST_STEPS:
                self.before.append(Step(name, float(count), self.at))
        else:
            if name not in self.later:
                self.later[name] = array("L", bytes(
                    array("L").itemsize * (PLACES + 1)))
            self.later[name][self.place] += count

    # ---- what came of it ------------------------------------------------

    def _result(self) -> Scan:
        spent, size = self.motion.spent, self.size
        end = max(self.last, 1)
        start = self.layer1
        if start is None:
            start = self.first_byte if self.first_byte is not None else end
            # (all of it was taken for preparation: what came later isn't)
            for s in self.before:
                if s.at is not None and s.at >= start and \
                        s.name in (TOOL_CHANGE, FIRST_USE):
                    self.later.setdefault(s.name, array("L", bytes(
                        array("L").itemsize * (PLACES + 1))))[
                        s.at * PLACES // size] += int(s.count)
            self.before = [s for s in self.before
                           if s.at is None or s.at < start]
        end = max(end, start + 1)
        sums, whole = array("d", [0.]), 0.
        for s in spent:                 # seconds before each place
            whole += s
            sums.append(whole)

        def until(byte: float) -> float:
            x = byte * PLACES / size
            i = min(PLACES, int(x))
            return sums[i] + (sums[i + 1] - sums[i]) * min(1., x - i)
        zero = until(start)
        moves = Table(start, end, [
            until(start + (end - start) * i / POINTS) - zero
            for i in range(POINTS)] + [whole - zero])
        later = [(int((place + .5) * size / PLACES), Step(name, float(n)))
                 for name, counts in self.later.items()
                 for place, n in enumerate(counts) if n]
        marks = None
        if self.marks:
            marks = Table.from_marks(start, end, [
                (b, m * 60.) for b, m in zip(self.marks_at, self.marks)])
        return Scan(Job(MOTION, self.before, zero, moves, later,
                        self.estimate), self.motion.moves, self.found, marks,
                    self.estimate)


def _text(body: bytes) -> str:
    return body.decode("utf-8", "replace")


def _estimate(text: bytes) -> Optional[float]:
    m = RX_ESTIMATE.search(text)
    if not m:
        return None
    if m["cura"]:
        return float(m["cura"])
    parts = RX_PART.findall(m["text"] or m["bambu"])
    return float(sum(int(n) * _UNIT[u.lower()] for n, u in parts)) \
        if parts else None


# ---- when there was no time to read it all ------------------------------


def marks_job(path: str, stop: Stop = lambda: False) -> Optional[Job]:
    """The slicer's own times (M73), found many times faster than the moves
    are worked out. No steps: the slicer's times hold some of them. None:
    the file has no marks."""
    size = os.path.getsize(path)
    at_, marks, layer1 = array("Q"), array("L"), None
    with open(path, "rb") as f:
        at, rest = 0, b""
        while True:
            if stop():
                raise Cancelled
            data = f.read(PIECE)
            if not data:
                break
            text = rest + data
            cut = text.rfind(b"\n") + 1 or len(text)
            whole = text[:cut]
            if layer1 is None:
                for line in re.finditer(
                        rb"^(?:;[^\n]*|SET_PRINT_STATS_INFO[^\n]*"
                        rb"CURRENT_LAYER=[1-9][^\n]*)", whole, re.M):
                    if line[0][:1] != b";" or \
                            RX_LAYER1.match(line[0][:80]):
                        layer1 = at + line.start()
                        break
            for m in RX_MARK.finditer(whole):
                if len(marks) < MOST_MARKS and (
                        not marks or marks[-1] != int(m[1])):
                    at_.append(at + m.start())
                    marks.append(min(int(m[1]), 100_000))
            at += cut
            rest = text[cut:]
    if not marks:
        return None
    start = layer1 if layer1 is not None else at_[0]
    end = max(start + 1, at_[-1] if marks[-1] == 0 else size)
    return Job(MARKS, moves=Table.from_marks(start, end, [
        (b, m * 60.) for b, m in zip(at_, marks)]))


def slicer_job(path: str) -> Job:
    """The slicer's one estimate, from the file's two ends."""
    size, found = os.path.getsize(path), None
    with open(path, "rb") as f:
        for at in (0, max(0, size - 8 * PIECE)):
            f.seek(at)
            found = _estimate(f.read(8 * PIECE))
            if found:
                break
    return Job(SLICER, estimate=found)


def read_job(path: str, settings: Optional[Settings] = None,
             stop: Stop = lambda: False,
             stop_fallback: Stop = lambda: False
             ) -> Tuple[Job, Union[Scan, None]]:
    """The best there is: the moves worked out; when `stop` ended that, the
    M73 marks; without those, or when `stop_fallback` says there is no time
    for them either, the slicer's estimate. `job.source` says which."""
    try:
        s = scan(path, settings, stop)
        if s.moves:
            return s.job, s
    except Cancelled:
        pass
    try:
        job = marks_job(path, stop_fallback)
    except Cancelled:
        job = None
    return job or slicer_job(path), None
