#!/usr/bin/env python3
"""snap:save:<name> then snap:<name>.   Run:  python3 test_engine_snapshots.py"""
import copy, unittest

import engine_testkit as kit


class Snapshots(unittest.TestCase):
    def start(self, *lamps, **config):
        self.eng = kit.start(*lamps, **config)
        return self.eng

    def send(self, *cmds, **settings):
        for cmd in cmds:
            self.eng.dispatch(cmd, settings)
        kit.settle(self.eng)

    def save(self, name):
        snaps = self.eng.cfg.setdefault("snapshots", {})
        old = snaps.get(name)
        self.eng.dispatch("snap:save:" + name, {})
        assert kit.wait_until(lambda: snaps.get(name) is not old), "not saved"
        return snaps[name]

    def test_an_effect_comes_back_with_its_settings(self):
        lamp = kit.FakeWled(fx=9)
        lamp.state["seg"][0].update(sx=200, ix=30, pal=11)
        self.start(lamp)
        want = copy.deepcopy(lamp.state["seg"][0])
        self.save("show")
        self.send("rouge", {"fx": 2, "sx": 10, "ix": 99, "pal": 3}, "snap:show")
        self.assertEqual(lamp.state["seg"][0], want)

    def test_an_older_snapshot_still_works(self):
        lamp = kit.FakeWled()
        self.start(lamp, snapshots={"old": {"L1": {"on": True, "bri": 40, "rgb": [1, 2, 3]}}})
        self.send("snap:old")
        seg = lamp.state["seg"][0]
        self.assertEqual((lamp.state["bri"], seg["col"][0], seg["sx"]), (102, [1, 2, 3, 0], 128))

    def test_an_offline_lamp_keeps_its_look(self):
        one, two = kit.FakeWled(bri=51), kit.FakeWled(bri=102)
        eng = self.start(one, two)
        first = self.save("show")
        two.down = True
        eng.lamps[1].ok = False
        eng.dispatch("bri:80", {"lamps": ["L1"]})
        second = self.save("show")
        self.assertEqual((second["L1"]["bri"], second["L2"]), (80, first["L2"]))

    def test_saving_with_every_lamp_offline_changes_nothing(self):
        lamp = kit.FakeWled()
        eng = self.start(lamp)
        first = dict(self.save("show"))
        eng.lamps[0].ok = False
        eng.dispatch("snap:save:show", {})
        self.assertTrue(kit.wait_until(
            lambda: "not saved" in open(eng.module.LOGFILE).read()))
        self.assertEqual(eng.cfg["snapshots"]["show"], first)

    def test_a_fade_does_not_wait_for_a_later_command(self):
        lamp = kit.FakeWled()
        self.start(lamp)
        self.send("noop", tt=2000)               # a command that sends nothing to the lamp
        self.send("rouge")
        self.assertNotIn("tt", lamp.posts[-1])
        self.send("vert", tt=2000)
        self.assertEqual(lamp.posts[-1]["tt"], 20)


if __name__ == "__main__":
    unittest.main()
