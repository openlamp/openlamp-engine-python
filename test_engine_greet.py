#!/usr/bin/env python3
"""The rainbow greeting, once per start.   Run:  python3 test_engine_greet.py"""
import time, unittest

import engine_testkit as kit

SYNC = {"enabled": True, "state": {"on": True, "col": [0, 100, 200], "bri": 153}}


class Greeting(unittest.TestCase):
    def test_a_lamp_that_comes_back_gets_no_second_sweep(self):
        lamp = kit.FakeWled()
        self.addCleanup(lamp.close)
        eng = kit.start(lamp, greet=True, sync=SYNC)
        self.assertTrue(kit.wait_until(lambda: lamp.state["bri"] == 153, 8))
        self.assertGreater(len(lamp.posts), 5)                   # the first sweep did run
        lamp.down = True
        eng.dispatch("rouge", {})                                # finds the link cut
        self.assertTrue(kit.wait_until(lambda: not eng.lamps[0].ok))
        lamp.posts.clear()
        lamp.apply({"bri": 10})
        lamp.down = False
        self.assertTrue(kit.wait_until(lambda: lamp.posts, 12))
        pressed = time.monotonic()
        eng.dispatch("blackout", {})
        self.assertTrue(kit.wait_until(lambda: not lamp.state["on"]))
        self.assertLess(time.monotonic() - pressed, 1)           # was 3 s: after the sweep
        self.assertLess(len(lamp.posts), 6)
        self.assertIn(153, [p.get("bri") for p in lamp.posts])   # the sync is still there


if __name__ == "__main__":
    unittest.main()
