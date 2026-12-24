#!/usr/bin/env python3
"""The lamp.py command, with and without the daemon.   Run:  python3 test_lamp.py"""
import contextlib, errno, http.server, io, json, os, stat, sys, tempfile, threading, types, unittest
import urllib.parse
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from engine_testkit import FakeWled  # noqa: E402
sys.modules.setdefault("tinytuya", types.ModuleType("tinytuya"))
import lamp  # noqa: E402


class Command(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "tuya-lamps.json")
        self.swept = []
        for name, value in (("CONFIG", self.path), ("API", "http://127.0.0.1:9"),
                            ("local_subnets", lambda: ["192.0.2"]),
                            ("find_ip_any_subnet", self.swept.append)):
            patch = mock.patch.object(lamp, name, value, create=True)
            patch.start()
            self.addCleanup(patch.stop)

    def config(self, *lamps, **more):
        with open(self.path, "w") as f:
            json.dump({"lamps": list(lamps), **more}, f)

    def saved(self):
        with open(self.path) as f:
            return json.load(f)

    def run_cli(self, *args):
        """Returns (exit status, everything printed)."""
        out, status = io.StringIO(), 0
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch.object(sys, "argv", ["lamp.py", *args]):
            try:
                lamp.main()
            except SystemExit as e:
                status = e.code if isinstance(e.code, int) else 1
                print("" if status == e.code else e.code)
        return status, out.getvalue()

    # ----- a WLED lamp, driven directly -----

    def test_wled_colour_brightness_and_power(self):
        fake = FakeWled(on=False, bri=40, fx=9)
        self.addCleanup(fake.close)
        self.config(fake.conf())
        self.assertEqual(self.run_cli("rouge")[0], 0)
        seg = fake.state["seg"][0]
        self.assertEqual((fake.state["on"], fake.state["bri"], seg["col"][0], seg["fx"]),
                         (True, 40, [230, 0, 40, 0], 0))
        self.run_cli("bri:80")
        self.assertEqual((fake.state["bri"], seg["col"][0]), (204, [230, 0, 40, 0]))
        self.run_cli("bri", "0")                       # the MIDI form: 0 = off
        self.assertFalse(fake.state["on"])
        self.assertEqual(self.swept, [])

    def test_wled_segment(self):
        fake = FakeWled()
        self.addCleanup(fake.close)
        self.config(fake.conf(segment=2))
        self.run_cli("vert")
        self.assertEqual(fake.posts[0]["seg"][0]["id"], 2)

    def test_one_bad_lamp_does_not_hide_the_others(self):
        fake = FakeWled()
        self.addCleanup(fake.close)
        self.config(fake.conf("good"), {"name": "bad", "type": "wled"})
        status, said = self.run_cli("rouge")
        self.assertEqual(status, 1)
        self.assertIn("good: rouge OK", said)
        self.assertIn("missing 'host'", said)

    # ----- bad input -----

    def test_an_unknown_action_touches_nothing(self):
        fake = FakeWled(on=False)
        self.addCleanup(fake.close)
        self.config(fake.conf(), {"name": "T", "device_id": "d", "local_key": "k",
                                  "mac": "aa:bb:cc:dd:ee:ff", "ips": {"192.0.2": "192.0.2.1"}})
        for args in (["rougge"], ["bri:abc"], ["bri", "loud"], ["snap:Mine"]):
            status, said = self.run_cli(*args)
            self.assertEqual(status, 1, args)
            self.assertNotIn("Traceback", said)
        self.assertEqual((fake.posts, self.swept), ([], []))

    def test_a_missing_or_broken_config_is_explained(self):
        status, said = self.run_cli("rouge")
        self.assertEqual(status, 1)
        self.assertIn("OPENLAMP_LAMPS", said)
        for text in ("{", "[]", "{}", '{"lamps": ["L1"]}', '{"lamps": {"L1": {}}}',
                     '{"lamps": [{"type": "wled", "host": "192.0.2.1"}]}'):
            with open(self.path, "w") as f:
                f.write(text)
            status, said = self.run_cli("rouge")
            self.assertEqual(status, 1)
            self.assertIn(self.path, said)

    def test_what_a_tuya_lamp_lacks_is_said_without_a_search(self):
        tuya = {"name": "T", "device_id": "d", "local_key": "k", "mac": "aa:bb:cc:dd:ee:ff"}
        self.config({k: v for k, v in tuya.items() if k != "local_key"})
        status, said = self.run_cli("rouge")
        self.assertEqual((status, self.swept), (1, []))
        self.assertIn("missing 'local_key'", said)
        self.config(tuya)
        with mock.patch.dict(sys.modules, tinytuya=None):
            status, said = self.run_cli("rouge")
        self.assertEqual((status, self.swept), (1, []))
        self.assertIn("tinytuya", said)

    # ----- the config file -----

    def test_the_config_is_written_whole_and_only_when_it_changed(self):
        fake = FakeWled()
        self.addCleanup(fake.close)
        self.config(fake.conf(), state={"color": "bleu"}, router={"ssid": "x"})
        os.chmod(self.path, 0o600)
        first = os.stat(self.path).st_ino
        self.run_cli("bri:50")
        self.assertEqual(os.stat(self.path).st_ino, first)          # untouched
        self.run_cli("rouge")
        self.assertEqual(self.saved()["state"], {"color": "rouge"})
        self.assertEqual(self.saved()["router"], {"ssid": "x"})
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        with mock.patch.object(lamp.json, "dump", side_effect=OSError("disk full")):
            self.assertEqual(self.run_cli("vert")[0], 0)            # the lamp did it
        self.assertEqual(self.saved()["state"], {"color": "rouge"})
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["tuya-lamps.json"])
        with mock.patch.object(lamp.os, "replace", side_effect=OSError(errno.EBUSY, "mounted alone")):
            self.run_cli("vert")
        self.assertEqual(self.saved()["state"], {"color": "vert"})

    # ----- through the daemon -----

    def daemon(self, answer):
        seen = []

        class Daemon(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)["c"][0])
                answer(self)

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), Daemon)
        threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        lamp.API = "http://127.0.0.1:%d" % srv.server_port
        return seen

    @staticmethod
    def reply(status, body):
        def answer(handler):
            handler.send_response(status)
            handler.end_headers()
            handler.wfile.write(json.dumps(body).encode())
        return answer

    def test_the_daemon_gets_the_action_as_typed(self):
        seen = self.daemon(self.reply(200, {"ok": True, "targets": ["L1"]}))
        with mock.patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:9", "no_proxy": ""}):
            for args, sent in ((["snap:My Look"], "snap:My Look"), (["Rouge"], "rouge"),
                               (["BLACKOUT"], "blackout"), (["Flash:Rouge"], "flash:rouge"),
                               (["Snap:Save:My Look"], "snap:save:My Look"),
                               (['{"scene":"Mine"}'], '{"scene":"Mine"}'),
                               (["wled:psave:new:A&B"], "wled:psave:new:A&B")):
                status, said = self.run_cli(*args)
                self.assertEqual((status, seen[-1]), (0, sent))
                self.assertIn("via plugin", said)

    def test_a_daemon_that_fails_is_not_bypassed(self):
        fake = FakeWled()
        self.addCleanup(fake.close)
        self.config(fake.conf())
        for answer in (self.reply(400, {"ok": False, "targets": []}),
                       self.reply(200, {"ok": False, "targets": ["L1"]}),
                       lambda handler: None):                       # closed without an answer
            self.daemon(answer)
            status, said = self.run_cli("rouge")
            self.assertEqual(status, 1)
            said.encode("cp1252")                                   # a Windows console prints it
            self.assertTrue(said.strip())
        self.assertEqual(fake.posts, [])
        self.daemon(self.reply(200, {"ok": False, "targets": ["L1", "L2"]}))
        status, said = self.run_cli("rouge")                        # which one? the daemon doesn't say
        self.assertEqual((status, "FAILED" in said, "offline" in said), (1, False, True))

    def test_a_daemon_cut_off_and_another_program_on_its_port(self):
        fake = FakeWled()
        self.addCleanup(fake.close)
        self.config(fake.conf())
        for raw, status, sent in ((b'HTTP/1.0 200 OK\r\nContent-Length: 60\r\n\r\n{"ok"', 1, 0),
                                  (b"SSH-2.0-whatever\r\n", 0, 1),
                                  (b'HTTP/1.0 404 No\r\n\r\n{"detail":"Not Found"}', 0, 2)):
            self.daemon(lambda handler, raw=raw: handler.wfile.write(raw))
            self.assertEqual(self.run_cli("rouge")[0], status, raw)
            self.assertEqual(len(fake.posts), sent, raw)


if __name__ == "__main__":
    unittest.main()
