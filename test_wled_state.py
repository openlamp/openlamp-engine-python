#!/usr/bin/env python3
"""A lamp gets back the state it had: greeting, blackout, sync.   Run:  python3 test_wled_state.py"""
import unittest

import engine_testkit as kit

WHITE = (0, 0, 0, 255)


class WledState(unittest.TestCase):
    def lamp(self, **state):
        lamp = kit.FakeWled(**state)
        self.addCleanup(lamp.close)
        return lamp

    def look(self, lamp):
        seg = lamp.state["seg"][0]
        return lamp.state["on"], round(lamp.state["bri"] / 2.55), tuple(seg["col"][0]), seg["fx"]

    def greeted(self, **state):
        """Connect a lamp in this state with the welcome sweep on; return its final look."""
        lamp = self.lamp(**state)
        before = self.look(lamp)
        eng = kit.start(lamp, greet=True)
        eng.lamps[0].q.put("noop")               # served once the greeting is over
        self.assertTrue(kit.wait_until(lambda: eng.lamps[0].q.empty(), 8))
        self.assertGreater(len(lamp.posts), 5)   # the sweep did run
        return before, self.look(lamp)

    def test_greeting_leaves_an_off_lamp_off(self):
        self.assertEqual(*self.greeted(on=False, bri=51, col=(0, 100, 200, 0)))

    def test_greeting_gives_white_back(self):
        self.assertEqual(*self.greeted(bri=102, col=WHITE))

    def test_restore_undoes_blackout(self):
        for state in ({"col": WHITE}, {"col": (9, 8, 7, 0), "fx": 5}):
            for presses in (1, 2):
                with self.subTest(presses=presses, **state):
                    lamp = self.lamp(**state)
                    before = self.look(lamp)
                    eng = kit.start(lamp)
                    for _ in range(presses):
                        eng.dispatch("blackout", {})
                    kit.settle(eng)
                    self.assertFalse(lamp.state["on"])
                    eng.dispatch("restore", {})
                    kit.settle(eng)
                    self.assertEqual(self.look(lamp), before)

    def test_a_blackout_outlives_a_greeting(self):
        lamp = self.lamp(bri=102)
        before, eng = self.look(lamp), kit.start(lamp)
        eng.dispatch("blackout", {})
        kit.settle(eng)
        eng.cfg["greet"], eng.lamps[0]._greeted = True, False
        eng.lamps[0].ok = False                              # it comes back after a power cut
        eng.dispatch("noop", {})
        self.assertTrue(kit.wait_until(lambda: len(lamp.posts) > 9 and not lamp.state["on"], 12))
        for cmd in ("blackout", "restore"):
            eng.dispatch(cmd, {})
        self.assertTrue(kit.wait_until(lambda: self.look(lamp) == before))

    def test_restore_survives_a_network_error(self):
        lamp = self.lamp(col=WHITE)
        before = self.look(lamp)
        eng = kit.start(lamp)
        eng.dispatch("blackout", {})
        kit.settle(eng)
        lamp.fail_next = 2                       # both tries of the first send
        eng.dispatch("restore", {})
        self.assertTrue(kit.wait_until(lambda: self.look(lamp) == before))
        eng.dispatch("vert", {})
        eng.dispatch("restore", {})              # and a second one still does nothing
        kit.settle(eng)
        self.assertNotEqual(self.look(lamp), before)

    def test_restore_gives_a_strip_zone_its_own_look(self):
        strip = self.lamp()
        strip.state["seg"].append(dict(strip.state["seg"][0], id=1, fx=7,
                                       col=[[1, 2, 3, 4], [0] * 4, [0] * 4]))
        eng = kit.start(strip)
        eng.lamps[0].c["segment"] = 1
        for cmd in ("blackout", "restore"):
            eng.dispatch(cmd, {})
        kit.settle(eng)
        self.assertEqual([(s["fx"], s["col"][0]) for s in strip.state["seg"]],
                         [(0, [0, 100, 200, 0]), (7, [1, 2, 3, 4])])

    def test_restore_leaves_a_lamp_that_was_off_alone(self):
        lamp = self.lamp(on=False)
        eng = kit.start(lamp)
        for cmd in ("blackout", "restore"):
            eng.dispatch(cmd, {})
        kit.settle(eng)
        self.assertFalse(lamp.state["on"])

    def test_a_blackout_remembers_what_it_turned_off_not_an_older_look(self):
        for off, lit in ((("off",), False), (("off", "on"), True)):
            lamp = self.lamp()
            eng = kit.start(lamp)
            for cmd in ("blackout", "rouge", "bri:80", *off, "blackout", "restore"):
                eng.dispatch(cmd, {})
            kit.settle(eng)
            self.assertEqual(lamp.state["on"], lit)
            eng.dispatch("on", {})
            kit.settle(eng)
            self.assertEqual(self.look(lamp), (True, 80, (*eng.module.lamp_mod.COLORS["rouge"], 0), 0))

    def test_restore_after_a_blackout_whose_reply_got_lost(self):
        lamp = self.lamp(col=WHITE)
        before, eng = self.look(lamp), kit.start(lamp)
        post = eng.lamps[0]._post

        def deaf(*a, **k):
            eng.lamps[0]._post = post
            post(*a, **k)
            raise OSError("timed out")
        eng.lamps[0]._post = deaf
        for cmd in ("blackout", "restore"):
            eng.dispatch(cmd, {})
        kit.settle(eng)
        self.assertEqual(self.look(lamp), before)

    def test_restore_tracks_the_white_it_gives_back(self):
        lamp = self.lamp(col=WHITE)
        eng = kit.start(lamp)
        for cmd in ("blackout", "restore"):
            eng.dispatch(cmd, {})
        kit.settle(eng)
        self.assertEqual(eng.lamps[0].tracked_state()["col"], list(WHITE))

    def test_an_off_lamp_given_an_effect_setting_is_still_off(self):
        for cmd in ("solid", "pal:3", "sbri:50"):
            lamp = self.lamp(on=False)
            eng = kit.start(lamp)
            for c in (cmd, "blackout", "restore"):
                eng.dispatch(c, {})
            kit.settle(eng)
            self.assertEqual((eng.lamps[0].is_on, lamp.state["on"]), (False, False), cmd)

    def test_white_is_tracked(self):
        lamp = self.lamp()
        eng = kit.start(lamp)
        for cmd, white in (("white:80", 255), ("rouge", 0), ('{"col":[1,2,3,40]}', 40)):
            eng.dispatch(cmd, {})
            kit.settle(eng)
            state = eng.lamps[0].tracked_state()
            self.assertEqual(state["col"], lamp.state["seg"][0]["col"][0], cmd)
            self.assertEqual((state["col"][3], len(state["rgb"])), (white, 3))

    def test_a_returning_lamp_copies_the_white_of_the_others(self):
        a, b = self.lamp(col=WHITE), self.lamp(on=False)
        eng = kit.start(a, b)
        eng.cfg["sync"] = {"enabled": True}
        self.assertEqual(eng.sync_patch(eng.lamps[1])["col"], list(WHITE))
        eng.lamps[0]._under_flash = {"on": True, "bri": 40, "rgb": [9, 8, 7]}     # it is flashing
        self.assertEqual(eng.sync_patch(eng.lamps[1]), {"on": True, "bri": 102, "col": [9, 8, 7]})

    def test_a_tuya_lamp_shows_a_wled_white_as_white(self):
        engine, sent = kit.load_engine({"lamps": []}), []
        tuya = engine.TuyaLamp({"name": "T"}, {})
        tuya._colour = lambda *rgb: sent.append(rgb)
        tuya._apply({"col": list(WHITE), "bri": 255})
        self.assertEqual(sent, [(255, 255, 255)])


if __name__ == "__main__":
    unittest.main()
