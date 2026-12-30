#!/usr/bin/env python3
"""What an idle WLED lamp's heartbeat does, and which lamp the sync copies.
Run:  python3 test_engine_heartbeat.py"""
import time, unittest

import engine_testkit as kit


class Heartbeat(unittest.TestCase):
    def start(self, *lamps, **config):
        eng = kit.start(*lamps, **config)
        for lamp in eng.lamps:
            lamp.HEARTBEAT = 0.05
        eng.dispatch("noop", {})                 # wakes them up from the wait of 9 s
        kit.settle(eng)
        return eng

    def test_a_change_made_elsewhere_is_seen(self):
        fake = kit.FakeWled(on=True, bri=128)
        lamp = self.start(fake).lamps[0]
        fake.apply({"on": False, "bri": 255})
        fake.apply({"on": False, "seg": [{"col": [[9, 8, 7, 0]]}]})
        self.assertTrue(kit.wait_until(lambda: not lamp.is_on))
        self.assertTrue(kit.wait_until(lambda: (lamp.bri, tuple(lamp.rgb)[:3]) == (100, (9, 8, 7))))

    def test_the_look_of_a_preset_is_known_soon(self):
        fake = kit.FakeWled(bri=128)
        eng = kit.start(fake)
        for cmd, bri in (("preset:3", 204), ({"ps": 4}, 51)):
            eng.dispatch(cmd, {})
            kit.settle(eng)
            fake.apply({"bri": bri})             # what the preset holds
            self.assertTrue(kit.wait_until(lambda: eng.lamps[0].bri == round(bri / 2.55), 3))

    def test_one_lost_answer_is_not_a_lost_lamp(self):
        fake = kit.FakeWled()
        eng = self.start(fake, greet=True)
        lamp, connects = eng.lamps[0], []
        connect = lamp._connect
        lamp._connect = lambda: connects.append(1) or connect()
        fake.down = True
        time.sleep(0.3)                          # at least one heartbeat goes unanswered
        fake.down = False
        time.sleep(1.2)
        self.assertEqual((connects, lamp.ok), ([], True))
        fake.down = True                         # but a lamp that is really gone is reported
        self.assertTrue(kit.wait_until(lambda: not lamp.ok, 3))

    def test_the_pulse_of_beatsync_is_not_a_look(self):
        fake = kit.FakeWled(bri=255)
        eng = self.start(fake)
        eng._beat_running = lambda: True
        time.sleep(0.2)
        fake.apply({"bri": 26})
        time.sleep(0.3)
        self.assertEqual(eng.lamps[0].bri, 100)


class Sync(unittest.TestCase):
    def test_a_lamp_in_its_greeting_is_not_a_reference(self):
        look = {"on": True, "col": [0, 100, 200], "bri": 153}
        one, two = kit.FakeWled(on=False), kit.FakeWled(col=(255, 0, 0, 0))
        two.down = True                          # comes up during the greeting of the first
        engine = kit.load_engine({"lamps": [one.conf("L1"), two.conf("L2")], "discover": False,
                                  "sync": {"enabled": True, "state": look}})
        sleep = time.sleep
        engine.time = type("time", (), dict(vars(time), sleep=lambda s: sleep(min(s, 0.3))))
        eng = engine.Engine()
        self.assertTrue(kit.wait_until(lambda: len(one.posts) >= 2))
        two.down = False
        self.assertTrue(kit.wait_until(lambda: all(l.ok for l in eng.lamps)))
        kit.settle(eng)
        for fake in (one, two):
            seg = fake.state["seg"][0]
            self.assertEqual((fake.state["on"], fake.state["bri"], seg["col"][0][:3]),
                             (True, 153, [0, 100, 200]))


if __name__ == "__main__":
    unittest.main()
