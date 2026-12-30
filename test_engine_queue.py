#!/usr/bin/env python3
"""A lamp slower than its commands stays current.   Run:  python3 test_engine_queue.py"""
import json, time, unittest

import engine_testkit as kit


class LampQueue(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = kit.load_engine({"lamps": []})

    def queued(self, *items):
        q = self.engine.LampQueue()
        for item in items:
            q.put(item)
        self.assertEqual(q.qsize(), len(q.queue))
        return [q.get_nowait() for _ in range(q.qsize())]

    def test_a_newer_patch_replaces_the_one_it_overrides(self):
        self.assertEqual(self.queued({"bri": 1}, {"bri": 2}, {"bri": 3}), [{"bri": 3}])
        self.assertEqual(self.queued({"bri": 1}, {"on": True, "bri": 2}), [{"on": True, "bri": 2}])

    def test_two_controls_moved_together_make_one_patch(self):
        self.assertEqual(self.queued({"on": True, "bri": 1}, {"col": [1, 2, 3]}, {"bri": 2}, {"fx": 3}),
                         [{"on": True, "bri": 2, "col": [1, 2, 3], "fx": 3}])
        self.assertEqual(self.queued({"cct": 1}, {"bri": 1}, {"cct": 2}, {"bri": 2}), [{"cct": 2, "bri": 2}])
        note = {"on": True, "col": [1, 2, 3], "bri": 9}          # it makes up for all that came before
        self.assertEqual(self.queued(note, {"bri": 0}, {"col": [4, 5, 6]}, note), [note])
        self.assertEqual(self.queued(*[{"bri": b} for b in (2, 1, 0, 1, 2, 1, 0)]), [{"bri": 1}, {"bri": 0}])

    def test_instant_pulses_replace_each_other(self):            # a beat
        self.assertEqual(self.queued({"bri": 255, "tt": 0}, {"bri": 50, "tt": 0}), [{"bri": 50, "tt": 0}])

    def test_everything_that_still_matters_is_kept_in_order(self):
        for items in (
            [{"on": False}, {"bri": 2}],                         # the second one lights it
            [{"bri": 2}, {"on": False}], [{"bri": 2}, {"bri": 0}], [{"bri": 0}, {"on": True}], [{"col": [1, 2, 3]}, {"bri": 0}],
            [{"col": [1, 2, 3]}, {"cct": 9}], [{"cct": 9}, {"col": [1, 2, 3]}],
            [{"on": "t"}, {"on": "t"}],                          # two toggles
            [{"bri": "~10"}, {"bri": "~10"}],                    # two steps
            [{"ps": 1}, {"ps": 2}], [{"bri": 1, "tt": 9}, {"bri": 2, "tt": 0}],
            [{"bri": 1, "tt": 9}, {"bri": 2, "tt": 9}], [{"bri": 1}, {"bri": 2, "tt": 0}], [{"bri": 1, "tt": 0}, {"bri": 2}],
            ["tt1:2000", {"bri": 1}, {"bri": 2}],                # a one-shot fade is for one command
            [{"bri": 1}, "rouge", {"bri": 2}], [{"bri": 1}, ("__snap__", {}, None), {"bri": 2}],
        ):
            self.assertEqual(self.queued(*items), items)

    def test_single_leds_waiting_go_together(self):              # strip mode
        def leds(*i, **more):
            return {**more, "seg": [{"i": list(i)}]}
        red, dim, off = [255, 0, 0], [99, 0, 0], [0, 0, 0]
        self.assertEqual(self.queued(leds(7, red, on=True), leds(3, dim, 4, dim), leds(3, off, 9, red)),
                         [leds(7, red, 3, off, 4, dim, 9, red, on=True)])
        for items in ([leds(1, red), {"bri": 5}, leds(1, off)],
                      [leds(1, red), {"seg": [{"id": 1, "i": [1, off]}]}],     # another segment
                      [leds(1, red), {"seg": [{"i": [1, off], "fx": 3}]}],
                      [leds(1, 9, red), leds(1, off)],                         # LEDs 1 to 9
                      [leds(1, red), leds(1, red, on=False)],
                      ["tt1:9", leds(1, red), leds(1, off)],
                      [leds(*[x for n in range(200) for x in (n, red)]),       # too long together
                       leds(*[x for n in range(200, 300) for x in (n, red)])]):
            self.assertEqual(self.queued(*items), items)

    def test_a_fader_does_not_lag_behind_the_hand(self):
        lamp = kit.FakeWled(delay=0.045)                         # a real bulb's round-trip
        self.addCleanup(lamp.close)
        eng = kit.start(lamp)
        for i in range(100):
            eng.dispatch(json.dumps({"bri": i + 1}), {})
            eng.dispatch(json.dumps({"col": [i, 0, 0]}), {})     # the other hand
            time.sleep(0.005)
        released = time.monotonic()
        self.assertTrue(kit.wait_until(lambda: lamp.state["bri"] == 100))
        self.assertLess(time.monotonic() - released, 0.5)        # was several seconds

    def test_an_unreachable_lamp_does_not_pile_up_commands(self):
        lamp = kit.FakeWled()
        self.addCleanup(lamp.close)
        eng = kit.start(lamp)
        lamp.down = True
        eng.dispatch("rouge", {})
        for i in range(500):
            eng.dispatch(json.dumps({"col": [i % 256, 0, 0]}), {})
        self.assertLess(eng.lamps[0].q.qsize(), 5)


if __name__ == "__main__":
    unittest.main()
