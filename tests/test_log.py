# SPDX-License-Identifier: GPL-3.0-or-later
import unittest

from . import support

core = support.module()
log = support.module("klipper.log")

LOG = """\
Starting something else
12-31 23:58:00.000:Starting SD card print, file: /x/gcodes/a b.gcode, position 0
12-31 23:58:01.000:Stats 1.0: gcodein=0 sd_pos=10 x=1
12-31 23:58:20.000:Success: Changed main state to PRINTING with action PRINT_BED_DETECTING
12-31 23:58:50.000:Success: Changed main state to PRINTING with action IDLE
12-31 23:59:00.000:Success: Set action code EXTRUDER2_FLOW_CALIBRATING
01-01 00:02:00.500:Success: Set action code IDLE
01-01 00:02:10.000:Success: Set action code BED_PREHEATING
01-01 00:02:20.000:Success: Set action code BED_LEVELING
01-01 00:03:10.000:Success: Set action code IDLE
01-01 00:04:00.000:Stats 2.0: sd_pos=500
01-01 00:05:00.000:extruder -> extruder2
01-01 00:05:02.500:Activating extruder extruder2
01-01 00:05:03.000:extruder2 -> extruder2
01-01 00:06:00.000:Exiting SD card print, lines=3, current_line_gcode=PAUSE, file_position=600
01-01 00:16:00.000:Starting SD card print, file: /x/gcodes/a b.gcode, position 600
01-01 00:20:00.000:Finished SD card print
01-01 00:20:00.100:Exiting SD card print, lines=9, current_line_gcode=, file_position=1000
01-01 01:00:00.000:Starting SD card print, file: /x/gcodes/c.gcode, position 0
Starting Klippy...
"""


class LogTest(unittest.TestCase):
    def test_events(self):
        jobs = list(log.jobs_in_log(LOG.splitlines(True), 2026))
        self.assertEqual([(j.file, j.whole) for j in jobs],
                         [("a b.gcode", True), ("c.gcode", False)])
        t0 = jobs[0].events[0][0]
        got = [(round(e[0] - t0, 1), *e[1:]) for e in jobs[0].events]
        self.assertEqual(got, [
            (0, "start"), (1, "position", 10),
            (20, "begin", "DEFECT_DETECTION_DETECT_BED"),
            (50, "end", "DEFECT_DETECTION_DETECT_BED"),
            (60, "begin", "SM_PRINT_FLOW_CALIBRATE"),
            (240.5, "end", "SM_PRINT_FLOW_CALIBRATE"),
            (250, "begin", "BED_MESH_CALIBRATE"),
            (310, "end", "BED_MESH_CALIBRATE"),
            (360, "position", 500),
            (420, "begin", "tool_change"), (422.5, "end", "tool_change"),
            (480, "pause"), (1080, "continue"), (1320, "finish")])

    def test_what_it_teaches(self):
        events = next(iter(log.jobs_in_log(
            (line.encode() for line in LOG.splitlines(True)), 2026))).events
        job = core.Job(core.MOTION, [
            core.Step("SM_PRINT_FLOW_CALIBRATE", 1, 20),
            core.Step("BED_MESH_CALIBRATE", 25, 30)], 0.,
            core.Table(400, 1000, [0, 300]),
            [(550, core.Step(core.TOOL_CHANGE))])
        row = core.row_from_events(job, events)
        self.assertEqual([(dict(e.counts), e.seconds)
                          for e in row.equations], [
            ({"SM_PRINT_FLOW_CALIBRATE": 1}, 180.5),
            ({"BED_MESH_CALIBRATE": 25}, 60),
            ({"(rest)": 1}, 360 - 240.5),
            ({"tool_change": 1, "end": 1}, 60)])

    def test_junk(self):
        for text in ("", "99-99 99:99:99.999:Finished SD card print\n",
                     "02-30 10:00:00.000:Starting SD card print, file: a, "
                     "position 0\n", "x" * 100_000):
            list(log.jobs_in_log([text], 2026))


if __name__ == "__main__":
    unittest.main()
