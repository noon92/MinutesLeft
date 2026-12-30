# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os
import random
import tempfile
import unittest

from . import support

core = support.module()
fitting = support.module("core.fit")
learning = support.module("core.learn")
Step, Job, Table = core.Step, core.Job, core.Table


def printed(job, start, layer1, end, *more):
    """The events of a print, in order."""
    return sorted([(start, "start"), (layer1, "layer1"), (end, "finish"),
                   *more], key=lambda e: e[0])


def simple(n=0, steps=(), seconds=1000., source=core.MOTION):
    later = [(1000 * (i + 1) // (n + 1), Step(core.TOOL_CHANGE))
             for i in range(n)]
    return Job(source, steps, 0., Table(0, 1000, [0, seconds]), later)


class TableTest(unittest.TestCase):
    def test_small_and_exact(self):
        random.seed(2)
        t = [0.]
        for _ in range(core.core.table.POINTS):
            t.append(t[-1] + random.random() * 500)
        a = Table(5000, 90_000_000, t)
        self.assertLess(len(a.pack()), 1024)
        b = Table.unpack(a.pack())
        self.assertEqual((b.start, b.end, len(b)), (a.start, a.end, 201))
        for place in (0, 5000, 77_777, 45_000_000, 90_000_000, 10 ** 12):
            self.assertAlmostEqual(a.at(place), b.at(place), 2)
        self.assertEqual(a.at(0), 0)
        self.assertAlmostEqual(a.at(10 ** 12), t[-1], 2)
        with self.assertRaises(ValueError):
            Table.unpack(b"12345")

    def test_marks(self):
        t = Table.from_marks(0, 1000, [(0, 600), (500, 300), (1000, 0)])
        self.assertAlmostEqual(t.at(250), 150, 0)
        self.assertEqual(t.total, 600)


class LearnTest(unittest.TestCase):
    def test_per_unit_without_knowing_what(self):
        """A made-up printer: 30 s of its own, 12 s for each XYZZY, 2 s a
        point of PLUGH; none of them is ever timed by itself."""
        random.seed(3)
        me = core.Learner()
        for _ in range(40):
            x, p = random.randrange(5), random.choice((0, 9, 25, 49))
            steps = [Step("XYZZY")] * x + ([Step("PLUGH", p)] if p else [])
            took = 30 + 12 * x + 2 * p + random.gauss(0, 1)
            job = simple(steps=steps)
            me.learn(core.row_from_events(
                job, printed(job, 0, took, took + 1000)))
        self.assertAlmostEqual(me.seconds["XYZZY"], 12, delta=.7)
        self.assertAlmostEqual(me.seconds["PLUGH"], 2, delta=.1)
        c = me.plan(simple(steps=[Step("XYZZY")] * 4 + [Step("PLUGH", 16)]))
        self.assertAlmostEqual(c.left(0.), 1000 + 30 + 48 + 32, delta=4)

    def test_changes_and_end(self):
        me = core.Learner()
        for i in range(20):
            job = simple(n=i % 6 * 3)
            took = 1000 + 14 + i % 6 * 3 * 3.5
            me.learn(core.row_from_events(
                job, printed(job, 0, 60, 60 + took)))
        self.assertAlmostEqual(me.seconds["tool_change"], 3.5, delta=.1)
        self.assertAlmostEqual(me.seconds["end"], 14, delta=.5)

    def test_one_odd_print_changes_little(self):
        me = core.Learner()
        for i in range(12):
            job = simple()
            end = 1070 if i != 11 else 4000
            me.learn(core.row_from_events(job, printed(job, 0, 60, end)))
        self.assertAlmostEqual(me.seconds["end"], 10, delta=1.5)

    def test_newer_prints_count_for_more(self):
        me = core.Learner()
        for i in range(60):
            job = simple()
            me.learn(core.row_from_events(
                job, printed(job, 0, 60, 1060 + (10 if i < 30 else 40))))
        self.assertAlmostEqual(me.seconds["end"], 40, delta=3)

    def test_turned_off(self):
        """The file asks for four; the user has one of them done."""
        steps = [Step("CAL", 1, i * 10) for i in range(4)]
        me = core.Learner()
        for n in (1, 2, 1, 0, 3, 1):
            job = simple(steps=steps)
            job.set_count("CAL", n)
            me.learn(core.row_from_events(
                job, printed(job, 0, 50 + 200 * n, 1050 + 200 * n)))
        self.assertAlmostEqual(me.seconds["CAL"], 200, delta=3)
        job = simple(steps=steps)
        job.set_count("CAL", 0)
        self.assertAlmostEqual(me.plan(job).left(0.), 1050, delta=3)

    def test_unknown_steps_are_named(self):
        c = core.Learner().plan(simple(n=1, steps=[Step("NEW")]))
        self.assertEqual(c.unknown, ("NEW", "tool_change"))

    def test_start_values(self):
        me = core.Learner({"CAL": 200.})
        self.assertAlmostEqual(
            me.plan(simple(steps=[Step("CAL")])).left(0.), 1200)

    def test_sources_dont_mix(self):
        me = core.Learner()
        for _ in range(5):
            job = simple()
            me.learn(core.row_from_events(job, printed(job, 0, 9, 1059)))
            job = simple(source=core.MARKS)
            me.learn(core.row_from_events(job, printed(job, 0, 9, 1309)))
        for source, left in ((core.MOTION, 1050), (core.MARKS, 1300)):
            c = me.plan(simple(source=source))
            c.layer1(9)
            self.assertAlmostEqual(c.left(9, 0), left, delta=5)
            self.assertEqual(c.source, source)


class PauseTest(unittest.TestCase):
    def row(self, *more, job=None):
        job = job or simple(n=2, steps=[Step("A", 1, 0), Step("B", 1, 50)])
        return core.row_from_events(job, printed(job, 0, 100, 2000, *more))

    def seconds(self, row, name):
        return [e.seconds for e in row.equations if name in e.counts]

    def test_pause_left_out(self):
        plain = self.row()
        paused = self.row((500, "pause"), (560, "pause"), (900, "continue"))
        self.assertEqual(self.seconds(plain, "end"), [900])
        self.assertEqual(self.seconds(paused, "end"), [500])

    def test_pause_that_never_went_on(self):
        row = self.row((500, "pause"))
        self.assertEqual(self.seconds(row, "end"), [])
        self.assertEqual(self.seconds(row, "(rest)"), [100])

    def test_step_a_pause_falls_into(self):
        row = self.row((10, "begin", "A"), (20, "pause"), (30, "continue"),
                       (40, "end", "A"), (50, "begin", "B"), (80, "end", "B"))
        self.assertEqual(self.seconds(row, "A"), [])
        self.assertEqual(self.seconds(row, "B"), [30])
        self.assertEqual(self.seconds(row, "(rest)"), [100 - 30 - 30])
        # ...a tool change: neither it nor its time counts
        row = self.row((500, "begin", "tool_change"), (505, "pause"),
                       (600, "continue"), (610, "end", "tool_change"))
        e = [e for e in row.equations if "end" in e.counts][0]
        self.assertEqual((e.counts["tool_change"], e.seconds), (1, 790))

    def test_by_the_place_in_the_file(self):
        """No step says that it runs: the place in the file stands still."""
        places = [(0, 0), (1, 0), (40, 50), (70, 60), (90, 80)]
        row = self.row(*((t, "position", p) for t, p in places))
        self.assertEqual(self.seconds(row, "A"), [40])
        self.assertEqual(self.seconds(row, "B"), [30])
        self.assertEqual(self.seconds(row, "(rest)"), [30])

    def test_clock_jumps(self):
        job = simple()
        self.assertIsNone(core.row_from_events(job, [
            (1000, "start"), (1100, "layer1"), (200, "finish")]))
        # (a second back is only jitter)
        self.assertTrue(core.row_from_events(job, [
            (1000, "start"), (1100, "layer1"), (1099, "said", 3),
            (2200, "finish")]))

    def test_cancelled_teaches_the_preparation(self):
        job = simple()
        row = core.row_from_events(job, [
            (0, "start"), (80, "layer1"), (300, "cancel")])
        self.assertEqual([e.seconds for e in row.equations], [80])
        for some in ([], [(0, "start")], [(0, "layer1"), (5, "finish")]):
            self.assertIsNone(core.row_from_events(job, some))


class OtherLevelsTest(unittest.TestCase):
    def test_middle(self):
        """The file and the slicer's own times (M73), which are 5 minutes
        short on this printer; steps named by the printer."""
        me = core.Learner()
        for i in range(10):
            job = Job(core.MARKS, [Step("bed levelling")] * (i % 2),
                      moves=Table.from_marks(0, 1000, [(0, 1800), (1000, 0)]))
            prep = 200 + 120 * (i % 2)
            me.learn(core.row_from_events(
                job, printed(job, 0, prep, prep + 2100)))
        c = me.plan(Job(core.MARKS, [Step("bed levelling")],
                        moves=Table.from_marks(0, 1000, [(0, 1800),
                                                         (1000, 0)])))
        self.assertAlmostEqual(c.left(0.), 2420, delta=4)
        c.layer1(320)
        self.assertAlmostEqual(c.left(1220, 500), 1200, delta=4)

    def test_basic(self):
        """The printer's own time left, always 10 % and a minute short."""
        me = core.Learner()
        random.seed(8)

        def steps(level):
            return [Step("levelling")] if level else []
        for i in range(25):
            real, prep = random.uniform(1500, 9000), 90 + 200 * (i % 2)
            said = [(prep + real * k / 6, "said",
                     (real * (1 - k / 6) - 60) / 1.1) for k in range(6)]
            said.insert(0, (1., "said", (real - 60) / 1.1))
            job = Job(core.PRINTER, steps(i % 2))
            me.learn(core.row_from_events(
                job, printed(job, 0, prep, prep + real, *said)))
        c = me.plan(Job(core.PRINTER, steps(True)))
        self.assertIsNone(c.left(0.))
        self.assertAlmostEqual(c.left(0., said=3000), 290 + 3360, delta=25)
        self.assertAlmostEqual(c.left(100., said=3000), 190 + 3360, delta=25)
        c.layer1(290)
        self.assertAlmostEqual(c.left(290., said=3000), 3360, delta=20)

    def test_one_estimate(self):
        me = core.Learner()
        for est in (600, 3600, 1800, 7200, 5000):
            job = Job(core.SLICER, estimate=est)
            me.learn(core.row_from_events(
                job, printed(job, 0, 60, 60 + est + 120)))
        c = me.plan(Job(core.SLICER, estimate=3000))
        self.assertAlmostEqual(c.left(0.), 3180, delta=10)
        c.layer1(60)
        self.assertAlmostEqual(c.left(1060.), 2120, delta=10)


class CountdownTest(unittest.TestCase):
    def plan(self):
        me = core.Learner({"A": 100., "B": 50., "(rest)": 10., "end": 20.,
                           "tool_change": 30.})
        return me.plan(simple(n=1, steps=[Step("A", 1, 10),
                                          Step("B", 1, 20)]))

    def test_preparation_by_name(self):
        c = self.plan()
        after = 1000 + 30 + 20
        self.assertAlmostEqual(c.left(0.), 160 + after)
        self.assertAlmostEqual(c.left(5.), 155 + after)
        c.begin("A", 10.)
        self.assertAlmostEqual(c.left(40.), 70 + 50 + after)
        self.assertAlmostEqual(c.left(500.), 50 + after)    # takes longer
        c.finish("A", 500.)
        self.assertAlmostEqual(c.left(500.), 50 + after)
        c.begin("NEVER HEARD OF", 500.)
        c.begin("B", 510.)
        self.assertAlmostEqual(c.left(530.), 30 + after)
        c.layer1(570.)
        self.assertAlmostEqual(c.left(570., 0), after)

    def test_preparation_by_place(self):
        c = self.plan()
        c = core.Learner({"A": 100., "B": 50., "end": 20.}).plan(Job(
            core.MOTION, [Step("A", 1, 10), Step("B", 1, 20)], 0.,
            Table(100, 1100, [0, 1000])))
        self.assertAlmostEqual(c.left(0., 10), 1170)
        self.assertAlmostEqual(c.left(60., 10), 1110)
        self.assertAlmostEqual(c.left(80., 15), 1070)   # A is over
        self.assertAlmostEqual(c.left(80., 20), 1070)
        self.assertAlmostEqual(c.left(100., 20), 1050)
        self.assertAlmostEqual(c.left(140., 101), 1019)
        self.assertTrue(c.printing)

    def test_printing(self):
        c = self.plan()
        c.layer1(160)
        self.assertAlmostEqual(c.left(160, 0), 1050, 1)
        self.assertAlmostEqual(c.left(999, 1000), 20, 1)
        self.assertAlmostEqual(c.left(999, 10 ** 9), 20, 1)
        self.assertAlmostEqual(c.percent(300, 100), 75)
        self.assertEqual(c.percent(0, 0), 100)
        self.assertIsNone(c.percent(5, None))

    def test_clock_goes_back(self):
        c = self.plan()
        c.begin("A", 100.)
        self.assertGreaterEqual(c.left(-50.), 0)
        self.assertLessEqual(c.left(-50.), 1210)

    def test_a_lookup_costs_nothing(self):
        import tracemalloc
        c = self.plan()
        c.layer1(160)
        c.left(200, 300)
        tracemalloc.start()
        for i in range(20_000):
            c.percent(i, c.left(i, i % 1000))
        size, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        self.assertLess(peak, 2000)


class StateTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "state.json")
        self.addCleanup(self.dir.cleanup)

    def learned(self, prints=20, names=3):
        me = core.Learner()
        for i in range(prints):
            job = simple(n=i % 4, steps=[Step(f"STEP {k}", 1 + i % 3)
                                         for k in range(names)])
            me.learn(core.row_from_events(
                job, printed(job, 0, 100 + 20 * (i % 3), 1200 + i % 4)))
        return me

    def write(self, data):
        with open(self.path, "wb") as f:
            f.write(data)

    def test_there_and_back(self):
        me = self.learned()
        me.save(self.path)
        again = core.Learner.load(self.path)
        self.assertEqual(again.problem, "")
        for name, s in me.seconds.items():
            self.assertAlmostEqual(again.seconds[name], s, 2)
        self.assertEqual(os.listdir(self.dir.name), ["state.json"])

    def test_missing(self):
        me = core.Learner.load(self.path)
        self.assertEqual((me.rows, me.problem), ([], ""))

    def test_damaged(self):
        me = self.learned()
        good = me.dump().encode()
        bad = [b"", b"{}", b"[]", b"null", b"\xff\xfe\0", good[:-5],
               good.replace(b'"v":1', b'"v":0'), b"[" * 60_000,
               b'{"v":1,"names":3,"rows":[]}', b" " * 100_000,
               b'{"v":1,"names":["a"],"rows":{"a":1}}']
        for data in bad:
            self.write(data)
            got = core.Learner.load(self.path)
            self.assertEqual(got.rows, [], data[:40])
            self.assertTrue(got.problem)
            self.assertTrue(got.learn(me.rows[-1]))

    def test_any_flipped_byte(self):
        good = self.learned().dump().encode()
        random.seed(4)
        for _ in range(300):
            data = bytearray(good)
            data[random.randrange(len(data))] = random.randrange(256)
            self.write(bytes(data))
            core.Learner.load(self.path).plan(simple(n=2)).left(0.)

    def test_odd_rows_are_left_out(self):
        self.write(json.dumps({"v": 1, "names": ["end"], "rows": [
            [[[0, 1], 14, 1]], [[[7, 1], 5, 1]], [[[0, "x"], 5, 1]], 5,
            [[[0, 1], float("nan"), 1]], [[[0, 1], 1e99, 1]]]}).encode())
        me = core.Learner.load(self.path)
        self.assertEqual(len(me.rows), 1)
        self.assertAlmostEqual(me.seconds["end"], 14, delta=1)

    def test_bounded(self):
        random.seed(6)
        me = core.Learner()
        for i in range(80):
            row = core.Row()
            for k in range(150):
                row.add({f"{i}-{k} " + "long name " * 9: random.random()},
                        random.random() * 100)
            me.rows.append(row)
        me._limit_names()
        self.assertLessEqual(len(me.dump()), learning.MOST_BYTES)
        for i in range(100):
            me = me if i else core.Learner()
            me.learn(core.Row([fitting.Equation({f"n{i}": 1.}, 5.)]))
        self.assertLessEqual(len(me.rows), learning.KEEP)
        self.assertLessEqual(len(me.seconds), learning.MOST_NAMES)

    def test_a_failed_write_leaves_the_old_one(self):
        me = self.learned()
        me.save(self.path)
        with self.assertRaises(OSError):
            me.save(os.path.join(self.dir.name, "no", "such", "folder"))
        self.assertFalse(core.Learner.load(self.path).problem)


if __name__ == "__main__":
    unittest.main()
