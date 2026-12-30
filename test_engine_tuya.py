#!/usr/bin/env python3
"""The Tuya driver, on a bulb that records what it is told.   Run:  python3 test_engine_tuya.py"""
import colorsys, json, time, types, unittest
from unittest import mock

from engine_testkit import load_engine, settle, wait_until


class FakeBulb:
    """What the driver uses of tinytuya.BulbDevice; dps is the state of the bulb."""
    dpset = {"switch": 20, "mode": 21, "brightness": 22, "colourtemp": 23, "colour": 24,
             "scene": 25, "timer": 26, "value_hexformat": "hsv16"}

    def __init__(self, dps=None):
        self.dps = dps or {"20": True, "21": "colour", "22": 600, "24": "00d203e80258"}
        self.sent = []

    def set_multiple_values(self, values, nowait=False):
        self.sent.append(values)
        self.dps.update({str(k): v for k, v in values.items()})
        return {"dps": {}}

    def rgb_to_hexvalue(self, r, g, b, fmt):
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        return "%04x%04x%04x" % (int(h * 360), int(s * 1000), int(v * 1000))

    def status(self):
        return {"dps": dict(self.dps)}

    def look(self):
        """(on, mode, hue or temperature, brightness in %)"""
        d = self.dps
        if d["21"] == "white":
            return d["20"], "white", d["23"], d["22"] // 10
        return d["20"], d["21"], int(d["24"][:4], 16), round(int(d["24"][8:], 16) / 10)

    def __getattr__(self, name):                # set_socketTimeout, heartbeat...
        return mock.Mock()


class Tuya(unittest.TestCase):
    def start(self, *bulbs, **config):
        names = ["L%d" % (i + 1) for i in range(len(bulbs))]
        engine = load_engine(dict({"discover": False, "greet": False, "lamps": [
            {"name": n, "device_id": n, "local_key": "k", "mac": ""} for n in names]}, **config))
        engine.tinytuya = types.SimpleNamespace(
            BulbDevice=lambda device_id, *a, **k: bulbs[names.index(device_id)])
        engine.TuyaLamp._resolve_ip = lambda lamp: "192.0.2.1"
        self.eng = engine.Engine()
        assert wait_until(lambda: all(l.ok for l in self.eng.lamps))

    def send(self, *cmds, lamps=()):
        for cmd in cmds:
            self.eng.dispatch(cmd, {"lamps": list(lamps)})
        settle(self.eng)

    def setUp(self):
        self.bulb = FakeBulb()
        self.start(self.bulb)
        self.send("rouge")
        self.red = self.bulb.look()[2]

    def test_brightness_keeps_the_colour_of_each_lamp(self):
        one, two = FakeBulb(), FakeBulb()
        self.start(one, two)
        self.send("rouge", lamps=["L1"])
        self.send("vert", lamps=["L2"])
        hues = one.look()[2], two.look()[2]
        self.send("bri:30")
        for bulb, hue in zip((one, two), hues):
            self.assertAlmostEqual(bulb.look()[2], hue, delta=1)       # 8-bit rounding
        self.assertEqual((one.look()[3], two.look()[3]), (30, 30))

    def test_brightness_keeps_a_custom_colour(self):
        self.send({"col": [255, 0, 255]}, "bri:80")
        self.assertEqual(self.bulb.look(), (True, "colour", 300, 80))

    def test_brightness_keeps_white(self):
        for bri in ("bri:80", "fort", {"bri": 204}):
            self.send("white:50:30", bri)
            self.assertEqual(self.bulb.look(), (True, "white", 300, 80), bri)
        self.send("rouge")
        self.assertEqual(self.bulb.look()[1:3], ("colour", self.red))

    def test_white_is_recognised_on_connect(self):
        bulb = FakeBulb({"20": True, "21": "white", "22": 500, "23": 700, "24": "00d203e80258"})
        self.start(bulb)
        self.send("bri:20")
        self.assertEqual(bulb.look(), (True, "white", 700, 20))

    def test_white_comes_back_after_a_blackout_or_a_snapshot(self):
        self.send("white:50:30", "blackout")
        self.assertFalse(self.bulb.look()[0])
        self.send("restore")
        self.assertEqual(self.bulb.look()[:2], (True, "white"))
        self.assertAlmostEqual(self.bulb.look()[2], 300, delta=4)       # cct goes through 0-255
        self.send("snap:save:w")
        wait_until(lambda: "w" in self.eng.cfg.get("snapshots", {}))
        json.dumps(self.eng.cfg)
        self.send("vert", "snap:w")
        self.assertEqual(self.bulb.look()[1], "white")

    def test_white_without_a_temperature(self):              # /syntax: white:pct[:temp]
        self.send("white:50:30", "white:70")
        self.assertEqual(self.bulb.look(), (True, "white", 300, 70))

    def test_off_wins_over_the_rest_of_the_patch(self):
        for patch in ({"on": False, "bri": 100}, {"on": False, "cct": 100}, {"bri": 0},
                      {"on": False, "col": [0, 255, 0]}, {"on": "t", "bri": 100}):
            self.send("on")
            del self.bulb.sent[:]
            self.send(patch)
            self.assertEqual(self.bulb.sent, [{20: False}], patch)

    def test_a_look_given_while_off_is_shown_at_the_next_on(self):
        for patch, look in (({"on": False, "col": [0, 255, 0], "bri": 128}, ("colour", 120, 50)),
                            ({"on": False, "cct": 255, "bri": 51}, ("white", 1000, 20))):
            for on in ("on", "toggle", {"on": True}):
                self.send("rouge", patch)
                self.assertFalse(self.bulb.look()[0])
                self.send(on)
                self.assertEqual(self.bulb.look(), (True,) + look)
        self.send("rouge", {"on": False, "cct": 51}, {"on": True, "bri": 51})
        self.assertEqual(self.bulb.look(), (True, "white", 200, 20))
        self.send("off", "on")                               # and only once
        self.assertEqual(self.bulb.sent[-1], {20: True})

    def test_a_look_given_while_off_survives_a_reconnect(self):
        lamp = self.eng.lamps[0]
        for lit, hue in ((False, 120), (True, self.red)):    # (lit meanwhile, by a wall switch or an app)
            self.send("rouge", {"on": False, "col": [0, 255, 0]})
            self.bulb.dps["20"] = lit
            lamp.ok = False
            self.send("noop")
            self.assertTrue(wait_until(lambda: lamp.ok))
            self.send("on")
            self.assertEqual(self.bulb.look()[:3], (True, "colour", hue))

    def test_off_is_not_undone_by_the_check_of_an_older_colour(self):
        self.send("vert")                                    # not checked: too soon after "rouge"
        self.send({"col": [0, 0, 255], "bri": 255, "tt": 5})
        self.eng.lamps[0]._last_verify_ts = 0                # the 8 s between two checks are over
        self.eng.dispatch("off", {})
        time.sleep(0.1)                                      # the check waits for an empty queue
        self.send()
        self.assertEqual(self.bulb.look()[:3], (False, "colour", 240))

    def test_a_patch_is_one_message(self):                   # each costs 150 to 300 ms
        del self.bulb.sent[:]
        self.send({"on": True, "col": [0, 255, 0], "bri": 255})
        self.assertEqual(len(self.bulb.sent), 1)
        self.assertEqual(self.bulb.look(), (True, "colour", 120, 100))
        self.send("off", {"on": True})
        self.assertTrue(self.bulb.look()[0])


if __name__ == "__main__":
    unittest.main()
