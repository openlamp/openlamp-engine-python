#!/usr/bin/env python3
"""midi-mapping.json loading and the calls to the engine.   Run:  python3 test_midi_config.py"""
import contextlib, http.server, io, json, os, sys, tempfile, threading, types, unittest
import urllib.parse
from unittest import mock

sys.modules.setdefault("rtmidi", types.ModuleType("rtmidi"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import midi  # noqa: E402


class Config(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "midi-mapping.json")
        patch = mock.patch.object(midi, "CONFIG", self.path)
        patch.start()
        self.addCleanup(patch.stop)

    def load(self, text):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(text)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            return midi.load_cfg(), out.getvalue()

    def test_a_partial_section_keeps_the_other_defaults(self):
        cfg, _ = self.load('{"mode": "strip", "strip": {"posfn": "keymap", "ledcount": 60}, "mpe": {"master": 16}}')
        self.assertEqual(cfg["strip"], {**midi.DEFAULT["strip"], "ledcount": 60})
        self.assertEqual(cfg["mpe"], {**midi.DEFAULT["mpe"], "master": 16})

    def test_a_partial_strip_lights_the_same_leds_as_before(self):
        for strip, leds in (('{"ledcount": 60}', {21: [0], 60: [26], 108: [59]}),        # interpolate
                            ('{"posfn": "direct"}', {10: [10], 60: [60]}),
                            ('{"posfn": "direct", "firstnote": 36}', {36: [0], 60: [24]})):
            br = midi.Bridge(self.load('{"strip": %s}' % strip)[0])
            self.assertEqual({note: br._strip_leds(note) for note in leds}, leds, strip)

    def test_a_name_encoded_by_hand_still_works(self):       # it was the only way before
        cfg, _ = self.load('{"channels": {"1": "S%C3%A9jour,Desk%20Lamp", "2": "50% #2", "3": "all"},'
                           ' "lamps": ["Bar%26Co"], "mpe": {"voices": ["Desk%20Lamp", "L2"]}}')
        self.assertEqual(cfg["channels"], {"1": "S\u00e9jour,Desk Lamp", "2": "50% #2", "3": "all"})
        self.assertEqual((cfg["lamps"], cfg["mpe"]["voices"]), (["Bar&Co"], ["Desk Lamp", "L2"]))
        self.load('{"mpe": null, "lamps": null}')

    def test_a_map_replaces_the_default_one(self):
        cfg, _ = self.load('{"channels": {"1": "Desk"}}')
        self.assertEqual(cfg["channels"], {"1": "Desk"})
        self.assertEqual(cfg["looks"], midi.DEFAULT["looks"])

    def test_the_defaults_are_not_shared(self):
        cfg, _ = self.load("{}")
        cfg["strip"]["ledcount"] = 1
        self.assertEqual(midi.DEFAULT["strip"]["ledcount"], 176)

    def test_a_broken_file_is_reported_and_kept(self):
        for text in ('{"mode": "strip",}', "[]"):
            cfg, said = self.load(text)
            self.assertEqual(cfg, midi.DEFAULT)
            self.assertIn("midi-mapping.json", said)
            with open(self.path) as f:
                self.assertEqual(f.read(), text)

    def test_the_first_run_writes_the_file_or_does_without(self):
        self.assertEqual(midi.load_cfg(), midi.DEFAULT)
        with open(self.path) as f:
            self.assertEqual(json.load(f), midi.DEFAULT)
        with mock.patch.object(midi, "CONFIG", os.path.join(self.path, "no", "folder.json")), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(midi.load_cfg(), midi.DEFAULT)


class Send(unittest.TestCase):
    def setUp(self):
        seen = self.seen = []

        class Engine(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                seen.append((q["c"][0], q.get("lamps", [""])[0]))
                body = json.dumps({"ok": True, "targets": [] if seen[-1][1] == "nobody" else ["L1"]})
                self.send_response(400 if q["c"][0] == "bad" else 200)
                self.end_headers()
                self.wfile.write(body.encode())

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), Engine)
        threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        patch = mock.patch.object(midi, "API", "http://127.0.0.1:%d" % srv.server_port)
        patch.start()
        self.addCleanup(patch.stop)

    def send(self, *a):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            midi.send(*a)
        return out.getvalue()

    def test_any_lamp_name_reaches_the_engine(self):
        for name in ("OpenLamp L1", "S\u00e9jour", "Bar&Co", "50% #2"):
            self.assertEqual(self.send('{"on":true}', [name]), "")
            self.assertEqual(self.seen[-1], ('{"on":true}', name))
        self.send("blackout", [])
        self.assertEqual(self.seen[-1], ("blackout", ""))

    def test_a_target_nobody_answers_to_is_reported_once(self):
        self.assertIn("nobody", self.send("on", ["nobody"]))
        self.assertEqual(self.send("on", ["nobody"]), "")

    def test_a_refusal_is_not_an_unreachable_engine(self):
        said = self.send("bad", [])
        self.assertIn("refused", said)
        self.assertNotIn("unreachable", said)

    def test_an_environment_proxy_is_ignored(self):
        with mock.patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:9", "no_proxy": ""}), \
                mock.patch("urllib.request._opener", None):        # urlopen() caches the proxies
            self.assertEqual(self.send("on", []), "")


if __name__ == "__main__":
    unittest.main()
