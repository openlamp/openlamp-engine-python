#!/usr/bin/env python3
"""A bad command is refused, a failing lamp is reconnected.   Run:  python3 test_engine_errors.py"""
import http.client, json, re, types, unittest, urllib.parse

import engine_testkit as kit


class Errors(unittest.TestCase):
    def setUp(self):
        self.lamp = kit.FakeWled()
        self.addCleanup(self.lamp.close)
        self.eng = kit.start(self.lamp)
        self.connects = 0
        driver = self.eng.lamps[0]
        connect = driver._connect

        def counted():
            self.connects += 1
            return connect()
        driver._connect = counted
        self.lamp.posts.clear()

    def test_a_bad_command_does_not_reconnect_the_lamp(self):
        for cmd in ("bri:abc", "set:rouge", "wled:fx:x", "preset:", "ruoge", '{"col":5}'):
            self.eng.dispatch(cmd, {})
        kit.settle(self.eng)
        self.assertEqual((self.connects, self.lamp.posts), (0, []))
        self.eng.dispatch("bri:40", {})
        kit.settle(self.eng)
        self.assertEqual(self.lamp.state["bri"], 102)

    def test_a_network_error_reconnects_and_replays(self):
        self.lamp.fail_next = 2                  # the POST and its built-in retry
        self.eng.dispatch("bri:40", {})
        kit.settle(self.eng)
        self.assertEqual((self.connects, self.lamp.state["bri"]), (1, 102))

    def test_an_undecodable_tuya_reply_is_a_lamp_failure(self):
        tuya = self.eng.module.TuyaLamp({"name": "T"}, {})

        def garbled(*a, **k):
            raise ValueError("bad frame")
        tuya.dev = types.SimpleNamespace(dpset={"switch": "20"}, set_multiple_values=garbled)
        with self.assertRaises(RuntimeError):
            tuya._dps(switch=True)

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.eng.module.API_PORT, timeout=3)
        self.addCleanup(conn.close)
        conn.request(method, path, body, headers or {})
        reply = conn.getresponse()
        return reply.status, json.loads(reply.read())

    def test_the_api_answers_a_bad_animation(self):
        for cmd in ("tempo:abc", "cycle:rouge@x", "flash:rouge@x"):
            status, body = self.request("GET", "/cmd?c=" + cmd)
            self.assertEqual((status, body["ok"]), (200, False), cmd)

    def test_the_api_says_when_it_does_not_know_a_word(self):
        for cmd, known in (("rougge", False), ("rouge", True), ("fort", True), ('{"bri":9}', True), ("bri:40", True)):
            body = self.request("GET", "/cmd?c=" + urllib.parse.quote(cmd))[1]
            self.assertEqual((body["ok"], "error" in body), (known, not known), cmd)

    def test_every_command_of_the_engine_is_known(self):
        with open(self.eng.module.__file__, encoding="utf-8") as f:
            source = f.read()
        words = set()
        for test in re.findall(r"cmd == (\".*?\")|cmd in (\(.*?\))|cmd\.startswith\((\(.*?\)|\".*?\")\)", source, re.S):
            words.update(re.findall(r'"(.+?)"', "".join(test)))
        self.assertGreater(len(words), 40)
        self.assertEqual([w for w in words if w != "{" and not self.eng.knows(w)], [])

    def test_the_api_refuses_what_is_not_a_patch(self):
        for body, headers in ((b"[1]", {}), (b"{", {}), (b"", {"Content-Length": "-1"}),
                              (b"", {"Content-Length": "x"})):
            self.assertEqual(self.request("POST", "/json/state", body, headers)[0], 400, headers)


if __name__ == "__main__":
    unittest.main()
