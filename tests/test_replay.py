# SPDX-License-Identifier: GPL-3.0-or-later
import os
import re
import unittest

from . import replay, support


@unittest.skipUnless(os.path.exists(os.path.join(support.DATA, "replay.json")),
                     "the recorded prints aren't in the repository")
class ReplayTest(unittest.TestCase):
    def test_as_good_as_the_trial(self):
        result = replay.replay()
        self.assertEqual([len(result[q]) for q in replay.CHECKS],
                         [137, 137, 137, 137, 28])
        for q in replay.CHECKS:
            self.assertLessEqual(replay.average(result[q]),
                                 replay.TRIAL[q], q)

    def test_job_start(self):
        """With the same figures to begin with, no worse than what Pushraker
        does; and counting the steps beats taking them as one."""
        r = replay.replay_start(replay.START)
        one = replay.replay_start(steps=lambda p: [])
        counted = replay.replay_start()
        a = {k: replay.average(v) for k, v in r.items()}
        self.assertLessEqual(a["preparation"], a["today preparation"])
        self.assertLessEqual(a["whole"], a["today whole"])
        self.assertLess(replay.average(counted["preparation"]),
                        .6 * replay.average(one["preparation"]))

    def test_nothing_personal(self):
        for i, p in enumerate(replay.load(), 1):
            self.assertRegex(p["name"], r"^print-\d{3}$")
            self.assertEqual(int(re.sub(r"\D", "", p["name"])), i)


if __name__ == "__main__":
    unittest.main()
