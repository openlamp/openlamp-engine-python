#!/usr/bin/env python3
"""tuya-lamps.json survives errors and is written only when needed.
Run:  python3 test_engine_config.py"""
import errno, json, os, shutil, stat, subprocess, sys, tempfile, unittest
from unittest import mock

import engine_testkit as kit

CONFIG = {"lamps": [], "discover": False}


class Config(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)     # an engine may still log there
        self.path = os.path.join(self.folder, "tuya-lamps.json")

    def read(self):
        with open(self.path) as f:
            return f.read()

    def test_a_failed_save_keeps_the_previous_file(self):
        engine = kit.load_engine(CONFIG, self.folder)
        before = self.read()
        with self.assertRaises(TypeError):
            engine.save_config({"lamps": [], "oops": object()})
        self.assertEqual(self.read(), before)
        engine.os.replace, real = self.boom, engine.os.replace
        self.addCleanup(setattr, engine.os, "replace", real)
        with self.assertRaises(OSError):
            engine.save_config({"lamps": []})
        engine.os.replace = real
        self.assertEqual(self.read(), before)
        self.assertEqual([n for n in os.listdir(self.folder) if n.startswith("tuya-lamps.json.")], [])

    @staticmethod
    def boom(*a):
        raise OSError("disk full")

    def test_a_file_that_cannot_be_replaced_is_written_in_place(self):
        engine = kit.load_engine(CONFIG, self.folder)
        for name, code in (("mkstemp", errno.EACCES), ("replace", errno.EBUSY)):   # Docker: -v file:file
            owner = engine.tempfile if name == "mkstemp" else engine.os
            with mock.patch.object(owner, name, side_effect=OSError(code, "no")):
                engine.save_config({"lamps": [], "x": name})
            self.assertEqual(json.loads(self.read())["x"], name)

    def test_a_change_just_before_the_end_is_saved(self):
        kit.load_engine(CONFIG, self.folder)
        code = ("import engine_testkit as kit, sys; eng = kit.load_engine(%r, sys.argv[1]).Engine(); "
                "kit.time.sleep(0.1); eng.dispatch('rouge', {})" % CONFIG)
        subprocess.run([sys.executable, "-W", "ignore", "-c", code, self.folder], check=True, cwd=kit.ROOT)
        self.assertEqual(json.loads(self.read())["state"]["color"], "rouge")

    def test_a_save_that_has_begun_is_finished(self):         # on a slow disk or network folder
        kit.load_engine(CONFIG, self.folder)
        code = ("import engine_testkit as kit, sys; m = kit.load_engine(%r, sys.argv[1]); eng = m.Engine()\n"
                "real, begun = m.os.fsync, []\n"
                "m.os.fsync = lambda fd: (begun.append(1), kit.time.sleep(1), real(fd))\n"
                "eng.dispatch('rouge', {}); kit.wait_until(lambda: begun)" % CONFIG)
        subprocess.run([sys.executable, "-W", "ignore", "-c", code, self.folder], check=True, cwd=kit.ROOT)
        self.assertEqual(json.loads(self.read())["state"]["color"], "rouge")
        self.assertEqual([n for n in os.listdir(self.folder) if n.startswith("tuya-lamps.json.")], [])

    def test_a_save_keeps_the_symlink_and_the_mode(self):
        real = os.path.join(self.folder, "synced.json")
        engine = kit.load_engine(None, self.folder)
        with open(real, "w") as f:
            json.dump(CONFIG, f)
        os.chmod(real, 0o640)
        os.symlink(real, self.path)
        engine.save_config({"lamps": [], "x": 1})
        self.assertTrue(os.path.islink(self.path))
        self.assertEqual(json.loads(self.read())["x"], 1)
        self.assertEqual(stat.S_IMODE(os.stat(real).st_mode), 0o640)

    def test_only_a_real_change_is_written(self):
        eng = kit.load_engine(CONFIG, self.folder).Engine()
        before = self.read()
        for cmd in ("bri:40", "off", "bleu"):              # "bleu" is already the stored colour
            eng.dispatch(cmd, {})
        eng._save_if_changed()
        self.assertEqual(self.read(), before)
        eng.dispatch("rouge", {})
        eng._save_if_changed()
        self.assertEqual(json.loads(self.read())["state"]["color"], "rouge")

    def test_first_run_without_a_file(self):
        eng = kit.load_engine(None, self.folder).Engine()
        eng.discover = False
        eng.dispatch("rouge", {})
        eng._save_if_changed()
        self.assertEqual(json.loads(self.read())["state"]["color"], "rouge")
        eng.dispatch("vert", {})
        eng._save_if_changed()                             # our own file: keep updating it
        self.assertEqual(json.loads(self.read())["state"]["color"], "vert")

    def test_first_run_whose_file_is_written_by_the_host(self):
        engine = kit.load_engine(None, self.folder)
        eng = engine.Engine()
        eng.discover = False
        engine.save_config(eng.cfg)                        # its settings window
        eng.dispatch("vert", {})
        eng._save_if_changed()
        self.assertEqual(json.loads(self.read())["state"]["color"], "vert")

    def test_a_file_that_appears_later_is_not_overwritten(self):
        eng = kit.load_engine(None, self.folder).Engine()
        eng.discover = False
        with open(self.path, "w") as f:
            json.dump({"lamps": [{"name": "L1", "local_key": "k"}]}, f)
        before = self.read()
        eng.dispatch("rouge", {})
        eng._save_if_changed()
        self.assertEqual(self.read(), before)


if __name__ == "__main__":
    unittest.main()
