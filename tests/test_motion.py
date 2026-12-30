# SPDX-License-Identifier: GPL-3.0-or-later
import math
import os
import tempfile
import unittest

from . import samples, support

core = support.module()
scan = support.module("klipper.scan")
limits = support.module("klipper.limits")


def read(text, settings=samples.LIMITS, **more):
    data = text if isinstance(text, bytes) else text.encode()
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "a.gcode")
        with open(path, "wb") as f:
            f.write(data)
        return scan.scan(path, settings, **more)


def seconds(text, settings=samples.LIMITS):
    job = read(text, settings).job
    return job.before_s + job.moves.total


class MotionTest(unittest.TestCase):
    def test_same_as_klipper_estimator(self):
        """klipper_estimator 3.7.3 says 22.6318 s and 966 moves, 0.25 s of
        which it adds to every file; the trial's version says 22.4."""
        s = read(samples.shapes())
        self.assertEqual(s.moves, 966)
        self.assertAlmostEqual(s.job.before_s + s.job.moves.total,
                               22.6318 - .25, delta=.0224)

    def test_one_move(self):
        # 100 mm at 100 mm/s, 1000 mm/s²: 0.1 s up, 0.1 s down, 90 mm flat
        # (smoothed: half the acceleration decides the top speed, not here)
        s = {"printer": {"max_velocity": 300, "max_accel": 1000}}
        self.assertAlmostEqual(seconds("G1 X100 F6000\n", s), 1.1, 2)

    def test_same_time_whatever_the_line_looks_like(self):
        a = seconds("G1 X100 Y5 F6000\nG1 X0 Y0\n")
        for text in ("g1 x100 y5 f6000\r\n  G1 X0 Y0 ; back\r\n",
                     "G0 X100 Y5 F6000\nG0 X0 Y0",
                     "G91\nG1 X100 Y5 F6000\nG1 X-100 Y-5\n"):
            self.assertAlmostEqual(seconds(text), a, 2, text)

    def test_waits_and_speed_factor(self):
        self.assertAlmostEqual(seconds("G4 P2500\nG4 S2\n"), 4.5, 2)
        slow = seconds("M220 S50\nG1 X200 F6000\n")
        self.assertAlmostEqual(slow, seconds("G1 X200 F3000\n"), 2)

    def test_full_circle(self):
        s = {"printer": {"max_velocity": 300, "max_accel": 100000,
                         "square_corner_velocity": 100}}
        t = seconds("G1 X10 F6000\nG2 X10 Y0 I-10 J0\n", s)
        self.assertAlmostEqual(t, (10 + 20 * math.pi) / 100, 1)

    def test_firmware_retraction(self):
        s = dict(samples.LIMITS, firmware_retraction={
            "retract_length": 2., "retract_speed": 20.,
            "unretract_speed": 10.})
        # 2 mm at 20 mm/s and at 10 mm/s; without the settings, nothing
        self.assertAlmostEqual(seconds("G10\nG11\nG11\n", s), .3, 1)
        self.assertEqual(seconds("G10\nG11\n"), 0)

    def test_settings_as_text_or_missing(self):
        m = limits.Limits({"printer": {"max_velocity": "500",
                                       "max_accel": "bad",
                                       "max_accel_to_decel": 1500}})
        self.assertEqual((m.velocity, m.accel, m.cruise_ratio),
                         (500., 3000., .5))
        self.assertEqual(len(limits.Limits(None).extruders), 1)

    def test_long_queue(self):
        """One straight line in 60,000 pieces: the queue stays short."""
        lines = [f"G1 X{i / 50:.2f} F36000" for i in range(60000)]
        self.assertAlmostEqual(seconds("\n".join(lines)), 1200 / 600, delta=.2)


if __name__ == "__main__":
    unittest.main()
