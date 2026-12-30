# SPDX-License-Identifier: GPL-3.0-or-later
import os
import random
import tempfile
import unittest

from . import samples, support
from .test_motion import read

core = support.module()
scan = support.module("klipper.scan")
mesh = support.module("klipper.mesh")


class ScanTest(unittest.TestCase):
    def test_steps_and_tools(self):
        s = read(samples.two_tools())
        self.assertTrue(s.layer1_found)
        self.assertEqual(s.estimate, 3723)
        self.assertEqual(s.job.counts_before(), {
            "PRINT_START": 1, "G28": 1, "first_use": 1, "CALIBRATE_FLOW": 2,
            "BED_MESH_CALIBRATE": 20, "M190": 1})
        self.assertEqual(s.job.counts_later(),
                         {"tool_change": 3, "first_use": 1})
        at = [x.at for x in s.job.before]
        self.assertEqual(at, sorted(at))
        text = samples.two_tools().encode()
        for step in s.job.before:
            if step.name != "first_use":
                self.assertTrue(text[step.at:].startswith(
                    step.name.encode()))

    def test_a_macro_nobody_knows_is_a_step(self):
        s = read("DO_THE_THING NOW=1\n;LAYER_CHANGE\nG1 X9 E1 F600\n")
        self.assertEqual(s.job.counts_before(), {"DO_THE_THING": 1})

    def test_layer_marks_in_the_settings_are_not_layers(self):
        s = read("; layer_change_gcode = ;LAYER_CHANGE\nPREPARE\n"
                 "; CHANGE_LAYER\nG1 X9 E1 F600\n")
        self.assertEqual(s.job.counts_before(), {"PREPARE": 1})

    def test_marks(self):
        s = read(samples.two_tools())
        self.assertTrue(30 * 60 < s.marks.total < 62 * 60)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.gcode")
            with open(path, "w") as f:
                f.write(samples.two_tools())
            job = scan.marks_job(path)
            self.assertEqual(job.source, core.MARKS)
            self.assertAlmostEqual(job.moves.total, s.marks.total, delta=60)
            self.assertEqual(scan.slicer_job(path).estimate, 3723)

    def test_what_is_used_is_said(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.gcode")
            with open(path, "w") as f:
                f.write(samples.two_tools())
            yes, no = (lambda: True), (lambda: False)
            for stops, source in (((no, no), core.MOTION),
                                  ((yes, no), core.MARKS),
                                  ((yes, yes), core.SLICER)):
                job, _ = scan.read_job(path, None, *stops)
                self.assertEqual(job.source, source)
                self.assertGreater(core.Learner().plan(job).left(0.), 0)


class HardFilesTest(unittest.TestCase):
    def test_cancelled(self):
        asked = []

        def stop():
            asked.append(1)
            return len(asked) > 3
        with self.assertRaises(scan.Cancelled):
            read("G1 X1 F600\n" * 100_000, stop=stop)
        self.assertEqual(len(asked), 4)     # at most 64 KB between two

    def test_cut_off(self):
        text = samples.two_tools().encode()
        for n in range(0, len(text), 7):
            read(text[:n])

    def test_empty_and_no_layers(self):
        self.assertEqual(read(b"").moves, 0)
        s = read("G28\nT0\nG1 X10 F600\nG1 X20 E1\nT1\nG1 X30 E1\n")
        self.assertFalse(s.layer1_found)
        self.assertEqual(s.job.counts_before(), {"G28": 1, "first_use": 1})
        self.assertEqual(s.job.counts_later(),
                         {"tool_change": 1, "first_use": 1})

    def test_huge_lines(self):
        plain = read("G1 X100 E1 F600\nG1 X0 E1\n")
        for size in (70_000, 1_000_000):
            for junk in (b";" + b"x" * size, b"G1 X" + b"1" * size):
                s = read(b"G1 X100 E1 F600\n" + junk + b"\nG1 X0 E1\n")
                self.assertAlmostEqual(
                    s.job.before_s + s.job.moves.total,
                    plain.job.before_s + plain.job.moves.total, 1)

    def test_places_after_a_huge_line(self):
        head = b"A_STEP\n;" + b"x" * 200_000 + b"\n"
        s = read(head + b"B_STEP\n;LAYER_CHANGE\nG1 X9 E1 F600\n")
        self.assertEqual([x.at for x in s.job.before], [0, len(head)])

    def test_not_text(self):
        random.seed(5)
        junk = bytes(random.randrange(256) for _ in range(200_000))
        read(junk)
        s = read("; caf\xe9\nMÄNNER\n".encode("latin-1") + junk
                 + b"\n;LAYER_CHANGE\nG1 X100 E1 F600\n")
        self.assertGreater(s.moves, 0)

    def test_bad_numbers(self):
        read("G1 X1.2.3 F-\nG1 X-- E..\nG1 F0\nM204 S0\nM220 S0\nG4 P-5\n"
             "SET_VELOCITY_LIMIT ACCEL=0 VELOCITY=nan\nT99999999999\n"
             "M73 P R\nG2 X1 Y1\nG3 X5 Y5 I1e9 J1\n"
             "EXCLUDE_OBJECT_DEFINE POLYGON=[[1\nG1 X50 F600\n")

    def test_many_steps(self):
        s = read("".join(f"STEP_{i}\n" for i in range(5000)))
        self.assertLessEqual(len(s.job.before), 200)


class MeshTest(unittest.TestCase):
    BED = samples.LIMITS["bed_mesh"]

    def points(self, command, config=None, *polygons):
        box = mesh.Box()
        for p in polygons:
            box.add(p)
        return mesh.points("BED_MESH_CALIBRATE " + command,
                           self.BED if config is None else config, box)

    def test_given_or_configured(self):
        self.assertEqual(self.points("PROBE_COUNT=7,5"), 35)
        self.assertEqual(self.points("PROBE_COUNT=6"), 36)
        self.assertEqual(self.points(""), 121)
        self.assertEqual(self.points("", {"probe_count": "5, 3"}), 15)
        self.assertEqual(self.points("", {"mesh_min": [0, 0]}), 9)
        self.assertEqual(self.points("", {}), 1)        # no settings

    def test_adaptive_as_documented(self):
        # Bed_Mesh.md: a 50x50 part of a 100x100 mesh of 7x7 gives 4x4
        bed = {"mesh_min": "25,25", "mesh_max": "125,125",
               "probe_count": "7,7"}
        square = [(50, 50), (100, 50), (100, 100), (50, 100)]
        self.assertEqual(self.points("ADAPTIVE=1", bed, square), 16)
        self.assertEqual(self.points("ADAPTIVE=0", bed, square), 49)

    def test_adaptive_edges(self):
        whole = [(-50, -50), (900, 900)]
        dot = [(100, 100), (101, 101)]
        strip = [(20, 100), (250, 105)]
        self.assertEqual(self.points("ADAPTIVE=1", None, whole), 121)
        self.assertEqual(self.points("ADAPTIVE=1", None, dot), 9)
        # 11 one way: the other needs 4
        self.assertEqual(self.points("ADAPTIVE=1", None, strip), 44)
        self.assertEqual(self.points("ADAPTIVE=1"), 121)    # no objects
        self.assertEqual(self.points("ADAPTIVE=1", {"probe_count": [5, 5]},
                                     dot), 1)               # no area
        self.assertGreater(
            self.points("ADAPTIVE=1 ADAPTIVE_MARGIN=60", None, dot), 9)

    def test_round_and_scans(self):
        bed = {"mesh_radius": 75, "round_probe_count": 5}
        self.assertEqual(self.points("", bed), 13)
        self.assertEqual(self.points("ADAPTIVE=1", bed, [(0, 0)]), 1)
        self.assertEqual(self.points("METHOD=rapid_scan"), 1)

    def test_from_the_file(self):
        """The objects of two_tools cover 40-110 x 40-70, 5 mm more on each
        side: 80/250 and 40/250 of 11 points, 4 x 2, so 4 x 3."""
        s = read(samples.two_tools("BED_MESH_CALIBRATE ADAPTIVE=1"))
        self.assertEqual(s.job.counts_before()["BED_MESH_CALIBRATE"], 12)


if __name__ == "__main__":
    unittest.main()
