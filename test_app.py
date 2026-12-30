#!/usr/bin/env python3
"""The desktop app: where it keeps its files, and its MIDI port.   Run:  python3 test_app.py

Starts app.py the way the PyInstaller bundle does, without building it."""
import contextlib, io, json, os, shutil, sys, tempfile, types, unittest
from unittest import mock

for name in ("rtmidi", "tinytuya"):
    sys.modules.setdefault(name, types.ModuleType(name))
ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
import app  # noqa: E402
import midi  # noqa: E402

BUNDLED = ("engine.py", "midi.py", "lamp.py")


class Packaged(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.bundle = os.path.join(folder.name, "OpenLamp", "_internal")
        self.user = os.path.join(folder.name, "home", ".config", "openlamp")
        os.makedirs(self.bundle)
        for f in BUNDLED:
            shutil.copy(os.path.join(ROOT, f), self.bundle)
        env = {k: v for k, v in os.environ.items() if k != "OPENLAMP_LAMPS_DIR"}
        for patch in (mock.patch.dict(os.environ, env, clear=True),
                      mock.patch.object(sys, "frozen", True, create=True),
                      mock.patch.object(sys, "_MEIPASS", self.bundle, create=True),
                      mock.patch.object(sys, "executable",
                                        os.path.join(folder.name, "OpenLamp", "OpenLamp")),
                      mock.patch.object(app, "USER_DIR", self.user),
                      mock.patch.object(app, "_run_tray", lambda *a: True)):
            patch.start()
            self.addCleanup(patch.stop)

    def launch(self):
        """Run app.main() up to its idle loop; returns its engine and midi modules."""
        modules, load = {}, app._load

        def without_network(name):
            mod = modules[name] = load(name)
            if name == "engine":
                mod.API_PORT, mod.discover_wled = 0, lambda *a: []
                mod.LOGFILE = os.devnull
            else:
                mod.start_bridge = lambda cfg: (None, mock.Mock(), None)
            return mod

        with mock.patch.object(app, "_load", without_network):
            app.main()
        return modules["engine"], modules["midi"]

    def test_first_start_with_nothing_but_the_bundle(self):
        engine, _ = self.launch()
        self.assertEqual(engine.CONFIG, os.path.join(self.user, "tuya-lamps.json"))
        self.assertEqual(sorted(os.listdir(self.user)), ["midi-mapping.json", "tuya-lamps.json"])
        self.assertEqual(sorted(f for f in os.listdir(self.bundle) if f.endswith((".py", ".json"))),
                         sorted(BUNDLED))

    def test_the_files_of_the_user_are_kept(self):
        os.makedirs(self.user)
        for name, content in (("tuya-lamps.json", {"lamps": [], "groups": {"front": ["L1"]}}),
                              ("midi-mapping.json", {"port_name": "Mine"})):
            with open(os.path.join(self.user, name), "w") as f:
                json.dump(content, f)
        engine, bridge = self.launch()
        self.assertEqual(engine.load_config()["groups"], {"front": ["L1"]})
        self.assertEqual(bridge.load_cfg()["port_name"], "Mine")


class Port(unittest.TestCase):
    def open(self, *ports, virtual=None):
        device = mock.Mock()
        device.open_virtual_port.side_effect = virtual
        device.get_ports.return_value = list(ports)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            return midi.open_port(device, "OpenLamp"), device, out.getvalue()

    def test_a_virtual_port_where_the_system_has_them(self):
        ok, device, _ = self.open()
        self.assertTrue(ok)
        device.open_port.assert_not_called()

    def test_windows_uses_the_port_made_by_loopmidi(self):
        ok, device, _ = self.open("Keyboard 0", "OpenLamp Feedback 1", "OpenLamp 2",
                                  virtual=NotImplementedError)
        self.assertTrue(ok)
        device.open_port.assert_called_once_with(2)

    def test_windows_without_that_port_says_what_to_do(self):
        ok, _, said = self.open("Keyboard 0", virtual=NotImplementedError)
        self.assertFalse(ok)
        self.assertIn("loopMIDI", said)

    def test_the_bridge_alone_ends_without_a_port(self):
        device = mock.Mock(**{"open_virtual_port.side_effect": NotImplementedError,
                              "get_ports.return_value": []})
        with mock.patch.object(midi.rtmidi, "MidiIn", lambda: device, create=True), \
                mock.patch.object(midi, "load_cfg", lambda: midi.DEFAULT), \
                contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit):
            midi.main()
        self.assertNotIn("open.", out.getvalue())


if __name__ == "__main__":
    unittest.main()
