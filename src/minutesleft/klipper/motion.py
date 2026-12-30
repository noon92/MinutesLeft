# SPDX-License-Identifier: GPL-3.0-or-later AND MIT
"""How long Klipper takes for the moves of a file.

The planner (the speed at corners, the look-ahead, the smoothing, arcs and
firmware retraction) is derived from klipper_estimator
(https://github.com/Annex-Engineering/klipper_estimator), MIT License,
Copyright (c) 2022 Lasse Dalegaard: the full text is in LICENSE-klipper_estimator.txt.
Different here: Python instead of Rust; G91, M220 and MINIMUM_CRUISE_RATIO
are followed; the filament's own limits also hold for wipes; each tool has
its extruder's limits; the time is kept by place in the file, not by move."""

import math
from typing import Any, List, Optional, Sequence

from .limits import Limits, number

_K = math.sqrt(2) - 1
_ANY = 99999999.9               # mm/s²: no limit
_AHEAD = 256                    # moves between two looks at the queue
_QUEUE = 20000                  # moves at most in the queue
_ARC_MOST = 20000               # pieces of one arc
_FAR = 1e6                      # mm: no printer goes there


class Motion:
    """Feed it the moves in order; `spent[place]` gathers the seconds."""

    def __init__(self, limits: Limits, places: int) -> None:
        self.limits = limits
        self.spent = [0.] * places
        self.moves = 0
        self.x = self.y = self.z = self.e = 0.
        self.feed = 100.                # mm/min, as in the file
        self.factor = self._factor_kept = 1.
        self._queue: List[tuple] = []
        self._since = 0
        self._retracted: Optional[Sequence[float]] = None
        r = limits.retraction or {}
        self._retract = [max(0., number(r.get(k), d)) for k, d in (
            ("retract_length", 0.), ("retract_speed", 20.),
            ("unretract_extra_length", 0.), ("unretract_speed", 10.),
            ("lift_z", number(r.get("z_hop_height"), 0.)))]
        self.tool(0)
        self.set_limits()

    # ---- the printer's state --------------------------------------------

    def set_limits(self, velocity: Optional[float] = None,
                   accel: Optional[float] = None,
                   corner: Optional[float] = None,
                   ratio: Optional[float] = None,
                   decel: Optional[float] = None) -> None:
        """SET_VELOCITY_LIMIT and M204."""
        m = self.limits
        if velocity is not None and velocity > 0:
            m.velocity = velocity
        if accel is not None and accel > 0:
            m.accel = accel
        if corner is not None and corner >= 0:
            m.corner = corner
        if ratio is not None and 0 <= ratio < 1:
            m.cruise_ratio = ratio
        elif decel is not None and decel > 0:
            m.cruise_ratio = 1 - min(1., decel / m.accel)
        self._deviation = m.corner ** 2 * _K / m.accel
        self._smooth = m.accel * (1 - m.cruise_ratio)

    def tool(self, n: int) -> None:
        e = self.limits.extruders
        self._ve, self._ae, self._jump = e[n] if 0 <= n < len(e) else e[0]

    def speed_factor(self, percent: Optional[float], keep: bool,
                     restore: bool) -> None:
        """M220 S.. B R"""
        old = self.factor
        if restore:
            self.factor = self._factor_kept
        if keep:
            self._factor_kept = old
        if percent is not None and percent > 0:
            self.factor = percent / 100

    def set_retraction(self, given: Any) -> None:
        for i, k in enumerate(("RETRACT_LENGTH", "RETRACT_SPEED",
                               "UNRETRACT_EXTRA_LENGTH", "UNRETRACT_SPEED",
                               "LIFT_Z")):
            if k in given:
                self._retract[i] = max(0., number(given[k],
                                                  self._retract[i]))

    # ---- moves ----------------------------------------------------------

    def retract(self, place: int) -> None:
        """G10"""
        if self.limits.retraction is None or self._retracted:
            return
        length, speed, extra, _, lift = self._retract
        self._alone(-length, speed, place)
        if lift:
            self.move(self.x, self.y, self.z + lift, self.e, place)
        self._retracted = (length + extra, lift)

    def unretract(self, place: int) -> None:
        """G11"""
        if not self._retracted:
            return
        length, lift = self._retracted
        self._retracted = None
        if lift:
            self.move(self.x, self.y, self.z - lift, self.e, place)
        self._alone(length, self._retract[3], place)

    def _alone(self, length: float, speed: float, place: int) -> None:
        if length and speed > 0:
            feed, factor, e = self.feed, self.factor, self.e
            self.feed, self.factor = speed * 60, 1.
            self.move(self.x, self.y, self.z, e + length, place)
            self.feed, self.factor, self.e = feed, factor, e

    def arc(self, x: float, y: float, z: float, e: float, i: float, j: float,
            k: float, clockwise: bool, plane: int, place: int) -> None:
        """G2 and G3, cut into straight pieces as Klipper does. `plane`:
        17, 18 or 19."""
        a, b, c = {18: (0, 2, 1), 19: (1, 2, 0)}.get(plane, (0, 1, 2))
        here, goal = (self.x, self.y, self.z), (x, y, z)
        to = (i, j, k)
        p, q = -to[a], -to[b]
        if not p and not q:
            self.move(x, y, z, e, place)
            return
        ca, cb = here[a] - p, here[b] - q
        ra, rb = goal[a] - ca, goal[b] - cb
        angle = math.atan2(p * rb - q * ra, p * ra + q * rb)
        if angle < 0:
            angle += 2 * math.pi
        if clockwise:
            angle -= 2 * math.pi
        if angle == 0 and here[a] == goal[a] and here[b] == goal[b]:
            angle = 2 * math.pi
        rise = goal[c] - here[c]
        long = math.hypot(math.hypot(p, q) * angle, rise)
        n = min(_ARC_MOST, max(1, int(long / self.limits.arc)))
        turn, e0 = angle / n, self.e
        at = [0., 0., 0.]
        for s in range(1, n):
            co, si = math.cos(s * turn), math.sin(s * turn)
            at[a] = ca + p * co - q * si
            at[b] = cb + p * si + q * co
            at[c] = here[c] + rise * s / n
            self.move(at[0], at[1], at[2], e0 + (e - e0) * s / n, place)
        self.move(x, y, z, e, place)

    def move(self, x: float, y: float, z: float, e: float, place: int
             ) -> None:
        """A straight move. What is queued is a tuple, by number:
        0 length, 1-3 direction, 4 filament per mm, 5 acceleration, 6 whether
        the head moves, 7 most speed² at its start, 8 most speed², 9 most
        change of speed², 10 and 11 the same as 7 and 9 smoothed, 12 place,
        13 corner deviation."""
        dx, dy, dz, de = x - self.x, y - self.y, z - self.z, e - self.e
        length = math.sqrt(dx * dx + dy * dy + dz * dz)
        if not length + abs(de) < _FAR:
            return                      # (a damaged line)
        self.x, self.y, self.z, self.e = x, y, z, e
        head = length >= 1e-9
        speed = self.feed / 60 * self.factor
        m = self.limits
        if head:
            if speed > m.velocity:
                speed = m.velocity
            accel, one = m.accel, 1 / length
            rx, ry, rz, re_ = dx * one, dy * one, dz * one, de * one
            smooth = 2 * length * self._smooth
        else:
            length = abs(de)
            if length < 1e-12:
                return
            accel, rx, ry, rz, re_ = _ANY, 0., 0., 0., de / length
            smooth = 2 * length * accel
        top = speed * speed
        change = 2 * length * accel
        if head and dz:
            r = length / abs(dz)
            top = min(top, (m.z_velocity * r) ** 2)
            accel = min(accel, m.z_accel * r)
            change = 2 * length * accel
            smooth = min(smooth, change)
        if de and (not head or de < 0 or not (dx or dy)):
            r = 1 / abs(re_)
            top = min(top, (self._ve * r) ** 2)
            accel = min(accel, self._ae * r)
            change = 2 * length * accel
            smooth = min(smooth, change)
        if top <= 0:
            return
        queue, start, start_smooth = self._queue, 0., 0.
        if queue and head:
            p = queue[-1]
            if p[6]:
                cos = -(rx * p[1] + ry * p[2] + rz * p[3])
                if cos <= .999999:
                    if cos < -.999999:
                        cos = -.999999
                    half = math.sqrt(.5 * (1 - cos))
                    r = half / (1 - half)
                    tan = .5 * half / math.sqrt(.5 * (1 + cos))
                    jump = abs(re_ - p[4])
                    start = min(
                        r * self._deviation * accel, r * p[13] * p[5],
                        length * tan * accel, p[0] * tan * p[5],
                        (self._jump / jump) ** 2 if jump else top,
                        top, p[8], p[7] + p[9])
                    start_smooth = min(start, p[10] + p[11])
        queue.append((length, rx, ry, rz, re_, accel, head, start, top,
                      change, start_smooth, smooth, place, self._deviation))
        self.moves += 1
        self._since += 1
        if self._since >= _AHEAD:
            self._since = 0
            self._plan(len(queue) < _QUEUE)

    def stop(self) -> None:
        """The head comes to rest: everything queued is over."""
        if self._queue:
            self._plan(False)

    def wait(self, seconds: float, place: int) -> None:
        """G4"""
        self.stop()
        if 0 < seconds < 86400:
            self.spent[place] += seconds

    # ---- the look-ahead -------------------------------------------------

    def _plan(self, more: bool) -> None:
        """Gives each queued move its speeds, last to first, and counts the
        time of those that later moves (`more`) can't change any longer."""
        queue, spent, sqrt = self._queue, self.spent, math.sqrt

        def done(m: tuple, start: float, cruise: float, end: float) -> None:
            h = .5 / m[5]
            s, c, e = sqrt(start), sqrt(cruise), sqrt(end)
            up, down = (cruise - start) * h, (cruise - end) * h
            flat = m[0] - up - down
            spent[m[12]] += up / ((s + c) * .5) + down / ((e + c) * .5) \
                + (flat / c if flat > 0 else 0.)

        count, open_ = len(queue), more
        next_, next_smooth, peak = 0., 0., 0.
        delayed: List[tuple] = []
        for i in range(count - 1, -1, -1):
            m = queue[i]
            reach = next_ + m[9]
            start = m[7] if m[7] < reach else reach
            reach_smooth = next_smooth + m[11]
            smooth = m[10] if m[10] < reach_smooth else reach_smooth
            if smooth < reach_smooth:
                if smooth + m[11] > next_smooth or delayed:
                    if open_ and peak:
                        count, open_ = i, False
                    peak = min(m[8], (smooth + reach_smooth) * .5)
                    if delayed:
                        if not open_ and i < count:
                            c = peak
                            for d, a, b in reversed(delayed):
                                c = min(c, a)
                                done(d, min(a, c), c, min(b, c))
                        delayed = []
                if not open_ and i < count:
                    c = min((start + reach) * .5, m[8], peak)
                    done(m, min(start, c), c, min(next_, c))
            else:
                delayed.append((m, start, next_))
            next_, next_smooth = start, smooth
        if not open_ and count:
            del queue[:count]
