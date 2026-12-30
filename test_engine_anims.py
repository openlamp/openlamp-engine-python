#!/usr/bin/env python3
"""flash / cycle on several lamps.   Run:  python3 test_engine_anims.py"""
import threading, time, unittest

import engine_testkit as kit

BLUE, RED = [0, 100, 200], [230, 0, 40]


class Animations(unittest.TestCase):
    def setUp(self):
        self.a, self.b = kit.FakeWled(bri=102), kit.FakeWled(bri=102)
        for lamp in (self.a, self.b):
            self.addCleanup(lamp.close)
        self.eng = kit.start(self.a, self.b)

    def send(self, cmd, *lamps, wait=0.0):
        self.eng.dispatch(cmd, {"lamps": list(lamps)})
        time.sleep(wait)

    def look(self, lamp):
        kit.settle(self.eng)
        return lamp.state["on"], lamp.state["bri"], lamp.state["seg"][0]["col"][0][:3]

    def test_flash_gives_the_look_back(self):
        self.send("flash:blanc@200", wait=0.1)
        self.assertEqual(self.look(self.a), (True, 255, [255, 255, 255]))
        time.sleep(0.3)
        self.assertEqual(self.look(self.a), (True, 102, BLUE))

    def test_flash_upon_flash_still_gives_the_look_back(self):
        for _ in range(3):
            self.send("flash:blanc@200", wait=0.05)
        time.sleep(0.4)
        self.assertEqual(self.look(self.a), (True, 102, BLUE))

    def test_flash_right_after_a_colour_gives_that_colour_back(self):
        self.a.delay = 0.1                       # the colour is still queued when flash starts
        self.send("rouge")
        self.send("flash:blanc@200", wait=0.6)
        self.assertEqual(self.look(self.a), (True, 102, RED))

    def test_flash_leaves_an_off_lamp_off_with_its_look(self):
        self.send("off")
        self.send("flash:blanc@200", wait=0.4)
        self.assertEqual(self.look(self.a), (False, 102, BLUE))

    def test_a_command_during_a_flash_applies_to_the_look_beneath(self):
        for cmd, want in (("rouge", (True, 102, RED)), ('{"col":[1,2,3]}', (True, 102, [1, 2, 3]))):
            with self.subTest(cmd):
                self.send("flash:blanc@300", wait=0.1)
                self.send(cmd, "L1", wait=0.4)
                self.assertEqual(self.look(self.a), want)
                self.assertEqual(self.look(self.b), (True, 102, BLUE))   # its flash ended normally

    def test_a_patch_during_a_flash_or_a_tempo_does_what_it_says(self):
        for anim in ("flash:blanc@5000", "tempo:60"):
            for lit, patch, want in ((True, {"bri": 0}, (False, 102)), (True, {"on": False}, (False, 102)),
                                     (True, {"on": "t"}, (False, 102)), (True, {"on": True}, (True, 102)),
                                     (False, {"bri": 200}, (True, 200)), (False, {"on": True}, (True, 102)),
                                     (False, {"col": RED}, (False, 102))):
                with self.subTest(anim=anim, lit=lit, patch=patch):
                    self.send({"on": True, "bri": 102, "col": BLUE})
                    self.send({"on": lit})
                    self.send(anim, wait=0.05)
                    self.send(patch)
                    on, bri, col = self.look(self.a)
                    self.assertEqual((on, bri), want)
                    self.assertEqual(col, patch.get("col", BLUE))

    def test_tempo_leaves_the_colour_alone(self):
        for stop in ("animstop", '{"fx":3}'):
            self.a.apply({"seg": [{"col": [[9, 8, 7]]}]})     # a preset, or the WLED app
            self.send("tempo:120", wait=0.1)
            self.send(stop)
            self.assertEqual(self.look(self.a), (True, 102, [9, 8, 7]))

    def test_a_one_shot_fade_goes_with_its_command(self):
        for anim in ("flash:blanc@5000", "tempo:60"):
            self.send(anim, wait=0.05)
            self.a.posts.clear()
            self.eng.dispatch("rouge", {"lamps": [], "tt": 2000})
            self.look(self.a)
            self.assertEqual([p.get("tt") for p in self.a.posts], [None, 20])

    def test_pulses_are_instant_even_on_a_lamp_that_fades(self):
        fading = kit.FakeWled(bri=102)
        self.addCleanup(fading.close)
        eng = kit.start(fading, lamps=[fading.conf(transition=20)])
        for anim, stop in (("flash:blanc@200", "noop"), ("tempo:120", "animstop")):
            with self.subTest(anim):
                fading.posts.clear()
                eng.dispatch(anim, {})
                time.sleep(0.4)
                eng.dispatch(stop, {})
                kit.settle(eng)
                self.assertEqual({p.get("tt") for p in fading.posts}, {0})
                self.assertGreaterEqual(len(fading.posts), 2)
        eng.dispatch("rouge", {})
        kit.settle(eng)
        self.assertEqual(fading.posts[-1]["tt"], 20)              # its own fade is for the rest

    def test_snapshots_ignore_the_flash_over_the_look(self):
        for anim in ("flash:blanc@5000", "tempo:60"):
            with self.subTest(anim):
                self.send("snap:save:one", "L1")
                self.send(anim, wait=0.05)
                self.send("snap:save:both", wait=0.1)
                self.assertEqual(self.eng.cfg["snapshots"]["both"]["L2"]["bri"], 40)
                self.send(anim, wait=0.05)
                self.send("snap:one")                         # L2 is not in it
                self.assertEqual([self.look(lamp) for lamp in (self.a, self.b)], [(True, 102, BLUE)] * 2)

    def test_an_event_put_there_by_the_host_is_set(self):
        event = self.eng.anims["L1"] = threading.Event()
        self.send("rouge")
        self.assertTrue(event.is_set())
        self.assertEqual(self.look(self.a), (True, 102, RED))

    def test_a_link_cut_at_the_end_of_a_flash_does_not_leave_it_white(self):
        self.send("flash:blanc@300", wait=0.1)
        self.a.down = True
        time.sleep(0.6)
        self.a.down = False
        kit.wait_until(lambda: self.a.state["bri"] == 102, 8)
        self.assertEqual(self.look(self.a), (True, 102, BLUE))

    def test_tempo_gives_the_brightness_back(self):
        for stop, want in (("animstop", (True, 102, BLUE)), ("rouge", (True, 102, RED))):
            with self.subTest(stop):
                self.send("tempo:120", wait=0.3)
                self.assertEqual(self.look(self.a), (True, 50, BLUE))
                self.send(stop)
                self.assertEqual(self.look(self.a), want)

    def test_animstop_ends_a_flash(self):
        self.send("flash:blanc@5000", wait=0.1)
        self.send("animstop")
        self.assertEqual(self.look(self.a), (True, 102, BLUE))

    def test_tempo_does_not_pile_up_on_a_lamp_that_is_away(self):
        self.a.down = True
        self.send("tempo:120", wait=2.0)
        self.assertLessEqual(self.eng.lamps[0].q.qsize(), 5)
        self.a.down = False
        self.send("animstop")

    def test_the_look_survives_a_network_error_at_the_end_of_a_flash(self):
        for cmd, want in ((None, BLUE), ('{"fx":3}', BLUE)):
            with self.subTest(cmd):
                self.send("flash:blanc@400", wait=0.2)
                self.a.fail_next = 2                 # the POST and its built-in retry
                if cmd:
                    self.send(cmd, "L1")
                time.sleep(1.0)
                self.assertEqual(self.look(self.a), (True, 102, want))

    def test_a_command_to_one_lamp_leaves_the_others_cycling(self):
        self.send("cycle:rouge,vert@400", wait=0.1)
        self.send("bleu", "L1", wait=0.1)
        self.b.posts.clear()
        time.sleep(0.9)
        self.assertGreaterEqual(len(self.b.posts), 2)
        self.assertEqual(self.look(self.a)[2], BLUE)
        self.send("animstop", wait=0.1)
        self.b.posts.clear()
        time.sleep(0.5)
        self.assertEqual(self.b.posts, [])

    def test_an_animation_without_lamps_starts_nothing(self):
        before = set(threading.enumerate())
        self.send("cycle:rouge,vert@400", "nobody")
        self.assertEqual(set(threading.enumerate()) - before, set())


if __name__ == "__main__":
    unittest.main()
