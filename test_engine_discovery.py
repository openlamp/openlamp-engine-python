#!/usr/bin/env python3
"""Finding WLED lamps on the network, and saving a preset in a free slot.

Run:  python3 test_engine_discovery.py"""
import http.server, json, threading, time, unittest, urllib.request
from unittest import mock

from engine_testkit import FakeWled, load_engine, settle, start, wait_until

INFO = {"ver": "0.15.0", "leds": {"count": 1}, "name": "WLED", "mac": "aabbccddee01"}
real_open = urllib.request.OpenerDirector.open      # what every HTTP request goes through


class Scan(unittest.TestCase):
    """discover_wled() on a subnet 10.0.0.x whose devices are served from 127.0.0.1."""

    def setUp(self):
        self.engine = load_engine()

    def device(self, answer):
        class Device(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                try:
                    answer(self.wfile)
                except OSError:                     # the scan hung up
                    pass

            def log_message(self, *a):
                pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Device)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return "127.0.0.1:%d" % srv.server_port

    def scan(self, *answers):
        """What a scan finds when 10.0.0.1, .2, .3... answer like this."""
        hosts = {"10.0.0.%d" % (i + 1): self.device(a if callable(a) else
                                                    lambda out, a=a: out.write(json.dumps(a).encode()))
                 for i, a in enumerate(answers)}

        def opened(self, url, data=None, timeout=None):
            host = url.split("/")[2]
            if host not in hosts:
                raise OSError("no route to host")
            return real_open(self, url.replace(host, hosts[host]), data, timeout)

        with mock.patch.object(urllib.request.OpenerDirector, "open", opened):
            return [d["host"] for d in self.engine.discover_wled(["10.0.0"])]

    def test_odd_devices_do_not_hide_the_lamp(self):
        self.assertEqual(self.scan(["not", "wled"], "text", None, 5, INFO), ["10.0.0.5"])

    def test_numbers_where_text_is_expected(self):
        self.assertEqual(self.scan(dict(INFO, name=12, mac=34)), ["10.0.0.1"])

    def test_a_device_that_never_stops_talking_is_left(self):
        def flood(out):
            while True:
                out.write(b"x" * 65536)

        def drip(out):
            for _ in range(200):
                out.write(b" ")
                time.sleep(0.1)

        begin = time.monotonic()
        self.assertEqual(self.scan(flood, drip, INFO), ["10.0.0.3"])
        self.assertLess(time.monotonic() - begin, 6)

    def test_the_order_does_not_depend_on_who_answers_first(self):
        def slow(out):
            time.sleep(0.2)
            out.write(json.dumps(INFO).encode())
        self.assertEqual(self.scan(dict(INFO, mac="aabbccddee02"), slow), ["10.0.0.2", "10.0.0.1"])


class Add(unittest.TestCase):
    """What the engine does with the lamps found."""

    def engine(self, **conf):
        self.lamp = FakeWled(info=INFO)
        self.addCleanup(self.lamp.close)
        eng = start(self.lamp)
        eng.lamps[0].c.update(conf)
        return eng

    def discover(self, eng, *hosts, mac=INFO["mac"]):
        found = [{"name": "WLED", "host": h, "type": "wled", "mac": mac} for h in hosts]
        with mock.patch.object(eng.module, "discover_wled", lambda: found):
            eng.discover_now()
        self.addCleanup(lambda: [setattr(l, "stop", True) for l in eng.lamps])
        return [l.c["host"] for l in eng.lamps]

    def test_a_lamp_configured_by_name_is_not_added_again(self):
        eng = self.engine()                         # no mac in the config
        self.assertEqual(self.discover(eng, "10.0.0.9"), [self.lamp.host])

    def test_a_lamp_with_two_addresses_is_added_once(self):
        eng = self.engine()
        hosts = self.discover(eng, "10.0.0.8", "10.0.0.9", mac="aabbccddee99")
        self.assertEqual(hosts, [self.lamp.host, "10.0.0.8"])

    def test_a_lamp_is_followed_only_when_it_has_moved(self):
        eng = self.engine(mac="AA:BB:CC:DD:EE:01")
        self.assertEqual(self.discover(eng, self.lamp.host, "10.0.0.9"), [self.lamp.host])
        self.assertEqual(self.discover(eng, "10.0.0.9"), ["10.0.0.9"])

    def test_a_lamp_whose_old_address_went_to_another_one_is_followed(self):
        for ours, other in (("aabbccddee01", "aabbccddee02"), ("aabbccddee02", "aabbccddee01")):
            eng = self.engine(mac=ours)             # the scan is sorted by mac: both orders
            old = self.lamp.host
            found = [{"name": n, "host": h, "type": "wled", "mac": m} for n, h, m in
                     sorted((("A", "10.0.0.9", ours), ("C", old, other)), key=lambda d: d[2])]
            with mock.patch.object(eng.module, "discover_wled", lambda: found):
                eng.discover_now()
            self.addCleanup(lambda lamps=eng.lamps: [setattr(l, "stop", True) for l in lamps])
            self.assertEqual({l.name: l.c["host"] for l in eng.lamps}, {"L1": "10.0.0.9", "C": old})

    def test_every_zone_of_a_strip_is_followed(self):
        eng = self.engine(mac=INFO["mac"])
        zone = eng.module.make_lamp({**eng.lamps[0].c, "name": "L2", "segment": 1}, eng.state)
        eng.lamps.append(zone)
        self.assertEqual(self.discover(eng, "10.0.0.9"), ["10.0.0.9", "10.0.0.9"])

    def test_a_lamp_configured_by_address_is_followed_once_lost(self):
        eng = self.engine()                         # no mac in the config
        self.lamp.down = True
        eng.lamps[0].q.put("rouge")
        self.assertTrue(wait_until(lambda: not eng.lamps[0].ok))
        self.assertEqual(self.discover(eng, "10.0.0.9"), ["10.0.0.9"])


class FreeSlot(unittest.TestCase):
    def save(self, presets):
        """The slot wled:psave:new writes to, None when it writes nothing."""
        lamp = FakeWled()
        self.addCleanup(lamp.close)
        eng = start(lamp)
        lamp.presets = presets
        eng.dispatch("wled:psave:new:Mine", {})
        settle(eng)
        return next((p["psave"] for p in lamp.posts if "psave" in p), None)

    def test_first_free_slot(self):
        self.assertEqual(self.save({"0": {}, "1": {}, "3": {}}), 2)

    def test_no_preset_is_overwritten(self):
        self.assertIsNone(self.save({str(i): {} for i in range(251)}))      # all 250 are used
        self.assertIsNone(self.save(None))                                  # unreadable: who knows


if __name__ == "__main__":
    unittest.main()
