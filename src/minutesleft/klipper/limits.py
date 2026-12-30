# SPDX-License-Identifier: GPL-3.0-or-later
"""A printer's limits, from Klipper's own settings: the dict that Klipper's
`configfile` object gives as `settings` (numbers), or the text values of a
printer.cfg."""

import math
from typing import Any, List, Mapping, Optional

Settings = Mapping[str, Mapping[str, Any]]


def number(v: Any, default: float) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    return x if math.isfinite(x) else default


def positive(v: Any, default: float) -> float:
    x = number(v, default)
    return x if x > 0 else default


def numbers(v: Any) -> List[float]:
    """"35, 6", [35, 6] or 5 -> a list; [] when it is none of these."""
    if isinstance(v, str):
        v = v.replace(",", " ").split()
    elif isinstance(v, (int, float)):
        v = [v]
    try:
        out = [float(x) for x in v]
    except (TypeError, ValueError):
        return []
    return out if all(map(math.isfinite, out)) else []


class Limits:
    """What the maths of the moves needs. The defaults are Klipper's, from
    its Config_Reference."""

    __slots__ = ("velocity", "accel", "cruise_ratio", "corner", "z_velocity",
                 "z_accel", "arc", "retraction", "extruders")

    def __init__(self, settings: Optional[Settings] = None) -> None:
        settings = settings or {}
        p = settings.get("printer") or {}
        self.velocity = positive(p.get("max_velocity"), 300.)
        self.accel = positive(p.get("max_accel"), 3000.)
        ratio, decel = p.get("minimum_cruise_ratio"), \
            p.get("max_accel_to_decel")
        if ratio is None and decel is not None:     # (Klipper before 2024)
            ratio = 1 - min(1., number(decel, self.accel) / self.accel)
        self.cruise_ratio = min(.999, max(0., number(ratio, .5)))
        self.corner = max(0., number(p.get("square_corner_velocity"), 5.))
        self.z_velocity = positive(p.get("max_z_velocity"), self.velocity)
        self.z_accel = positive(p.get("max_z_accel"), self.accel)
        self.arc = positive((settings.get("gcode_arcs") or {}).get(
            "resolution"), 1.)
        self.retraction = settings.get("firmware_retraction")
        # Each extruder's: velocity and acceleration of moves of the
        # filament alone, and the sudden change of its speed
        self.extruders: List[tuple] = []
        for i in range(64):
            e = settings.get(f"extruder{i or ''}")
            if e is None:
                break
            self.extruders.append(self._extruder(e))
        if not self.extruders:
            self.extruders.append(self._extruder({}))

    def _extruder(self, e: Mapping[str, Any]) -> tuple:
        nozzle = positive(e.get("nozzle_diameter"), .4)
        thread = positive(e.get("filament_diameter"), 1.75)
        share = 4 * nozzle ** 2 / (math.pi * (thread / 2) ** 2)
        return (positive(e.get("max_extrude_only_velocity"),
                         self.velocity * share),
                positive(e.get("max_extrude_only_accel"),
                         self.accel * share),
                max(0., number(e.get("instantaneous_corner_velocity"), 1.)))
