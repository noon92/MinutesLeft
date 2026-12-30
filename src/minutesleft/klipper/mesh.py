# SPDX-License-Identifier: GPL-3.0-or-later
"""How many points a bed mesh will probe.

After Klipper's documentation (Bed_Mesh.md: "Adaptive Meshes" and the
interpolation limits; Config_Reference.md: [bed_mesh]). No code was copied
from Klipper (GPL-3.0), but its bed_mesh.py was read before this was written:
see "Licence" in README.md. The mesh area is what the objects cover plus the margin, inside the
configured area, and each axis gets its share of the configured points,
rounded up. At least 3 an axis; 4 when the other has more than 6, because
lagrange stops at 6 and bicubic needs 4."""

import math
import re
from typing import Any, List, Mapping, Optional, Sequence, Tuple

from .limits import number, numbers

Point = Tuple[float, float]
RX_PARAM = re.compile(r"([A-Za-z_][A-Za-z_0-9]*)\s*=\s*(\"[^\"]*\"|\S+)")
RX_NUMBER = re.compile(r"-?\d+(?:\.\d*)?|-?\.\d+")
MOST = 100_000                  # points; more isn't a mesh


def params(line: str) -> Mapping[str, str]:
    """NAME=value pairs of a command, the names in capitals."""
    return {k.upper(): v.strip('"') for k, v in RX_PARAM.findall(line)}


def corners(line: str) -> List[Point]:
    """The polygon of an EXCLUDE_OBJECT_DEFINE line."""
    i = line.upper().find("POLYGON=")
    if i < 0:
        return []
    v = [float(x) for x in RX_NUMBER.findall(
        line[i + 8:].split("]]")[0])]
    return list(zip(v[::2], v[1::2]))


class Box:
    """The area that objects cover, kept as four numbers."""

    __slots__ = ("low", "high")

    def __init__(self) -> None:
        self.low: Optional[Point] = None
        self.high: Optional[Point] = None

    def add(self, points: Sequence[Point]) -> None:
        if not points:
            return
        if self.low is not None and self.high is not None:
            points = [*points, self.low, self.high]
        xs, ys = zip(*points)
        self.low, self.high = (min(xs), min(ys)), (max(xs), max(ys))


def points(command: str, config: Optional[Mapping[str, Any]],
           objects: Optional[Box] = None) -> int:
    """The points BED_MESH_CALIBRATE will probe; 1: can't be known."""
    p, config = params(command), config or {}
    if "scan" in p.get("METHOD", "").lower():
        return 1                # (a sweep of an eddy-current probe: not yet)
    radius = number(p.get("MESH_RADIUS", config.get("mesh_radius")), 0.)
    adaptive = number(p.get("ADAPTIVE"), 0.) != 0
    if radius > 0:
        n = int(number(p.get("ROUND_PROBE_COUNT",
                             config.get("round_probe_count")), 5.))
        # (how an adaptive mesh shrinks a round one isn't documented)
        return 1 if adaptive or not 1 < n < 1000 else _round(n)
    count = numbers(p.get("PROBE_COUNT", config.get("probe_count")))
    if not count and "PROBE_COUNT" not in p and config:
        count = [3., 3.]        # Klipper's default
    if not 1 <= len(count) <= 2:
        return 1
    nx, ny = int(count[0]), int(count[-1])
    if adaptive and objects is not None and objects.low and objects.high:
        low, high = numbers(config.get("mesh_min")), \
            numbers(config.get("mesh_max"))
        if len(low) != 2 or len(high) != 2 or \
                high[0] <= low[0] or high[1] <= low[1]:
            return 1
        margin = number(p.get("ADAPTIVE_MARGIN",
                              config.get("adaptive_margin")), 0.)
        n = []
        for axis, most in ((0, nx), (1, ny)):
            a = max(low[axis], objects.low[axis] - margin)
            b = min(high[axis], objects.high[axis] + margin)
            share = max(0., b - a) / (high[axis] - low[axis])
            n.append(math.ceil(most * share))
        least = 4 if max(n) > 6 and min(n) < 4 else 3
        nx, ny = max(least, n[0]), max(least, n[1])
    return nx * ny if 0 < nx * ny <= MOST else 1


def _round(n: int) -> int:
    """A square grid of n points across, those within the circle."""
    half = n // 2
    return sum(x * x + y * y <= half * half
               for x in range(-half, half + 1)
               for y in range(-half, half + 1))
