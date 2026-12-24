#!/usr/bin/env python3
"""JSON state patches reach a WLED lamp intact.   Run:  python3 test_wled_patch.py"""
import json, sys, types, unittest

import engine_testkit as kit


class WledPatch(unittest.TestCase):
    def setUp(self):
        self.lamp = kit.FakeWled()
        self.addCleanup(self.lamp.close)

    def send(self, eng, patch):
        """Dispatch one patch and return what the lamp received."""
        self.lamp.posts.clear()
        eng.dispatch(json.dumps(patch), {})
        kit.settle(eng)
        return self.lamp.posts

    def test_strip_mode_note_lights_its_pixel(self):
        sys.modules.setdefault("rtmidi", types.ModuleType("rtmidi"))
        import midi
        eng = kit.start(self.lamp)
        real_send, self.lamp.posts[:] = midi.send, []
        self.addCleanup(setattr, midi, "send", real_send)
        midi.send = lambda cmd, lamps: eng.dispatch(cmd, {"lamps": lamps})
        strip = dict(midi.DEFAULT["strip"], posfn="direct", firstnote=0, fade_ms=0)
        midi.Bridge(dict(midi.DEFAULT, mode="strip", strip=strip)).dispatch([0x90, 12, 127])
        kit.settle(eng)
        self.assertEqual(self.lamp.posts, [{"on": True, "seg": [{"i": [12, [0, 255, 128]]}]}])

    def test_native_segments_pass_through(self):
        eng = kit.start(self.lamp)
        segs = [{"id": 0, "fx": 3}, {"id": 2, "col": [[1, 2, 3]]}]
        self.assertEqual(self.send(eng, {"seg": segs}), [{"seg": segs}])

    def test_flat_keys_are_shorthand_for_the_first_segment(self):
        eng = kit.start(self.lamp)
        self.assertEqual(self.send(eng, {"col": [9, 8, 7], "seg": {"i": [0, [1, 1, 1]]}}),
                         [{"seg": [{"col": [[9, 8, 7]], "i": [0, [1, 1, 1]]}]}])

    def test_configured_segment_applies_unless_the_patch_names_one(self):
        eng = kit.start(self.lamp)
        eng.lamps[0].c["segment"] = 4
        self.assertEqual(self.send(eng, {"seg": [{"fx": 1}]}), [{"seg": [{"fx": 1, "id": 4}]}])
        self.assertEqual(self.send(eng, {"seg": [{"id": 1, "fx": 1}]}),
                         [{"seg": [{"id": 1, "fx": 1}]}])

    def test_the_colour_of_another_zone_is_not_the_colour_of_this_lamp(self):
        eng = kit.start(self.lamp)
        self.send(eng, {"seg": [{"id": 1, "col": [[255, 0, 0]]}]})
        self.assertEqual(eng.lamps[0].rgb, (0, 100, 200))
        self.send(eng, {"seg": [{"id": 1, "col": [[255, 0, 0]]}, {"id": 0, "col": [[7, 8, 9]]}]})
        self.assertEqual(eng.lamps[0].rgb, (7, 8, 9))

    def test_a_colour_without_three_values_is_not_tracked(self):       # [] = as it is, [K] = a white
        eng = kit.start(self.lamp)
        for patch in ({"col": [4000]}, {"seg": [{"col": [[4000]]}]}, {"seg": [{"col": [[], [255, 0, 0]]}]}):
            self.send(eng, patch)
            self.assertEqual(eng.lamps[0].rgb, (0, 100, 200), patch)

    def test_relative_brightness_is_sent_once(self):
        eng = kit.start(self.lamp)
        self.assertEqual([p["bri"] for p in self.send(eng, {"bri": "~10"})], ["~10"])
        self.assertEqual(eng.lamps[0].bri, round((128 + 10) / 2.55))

    def test_tracked_power_follows_the_lamp(self):
        eng = kit.start(self.lamp)
        for patch in ({"on": "t"}, {"col": [255, 0, 0]}, {"on": "t"}, {"bri": 0}, {"bri": 90}):
            self.send(eng, patch)
            self.assertEqual(eng.lamps[0].is_on, self.lamp.state["on"], patch)


if __name__ == "__main__":
    unittest.main()
