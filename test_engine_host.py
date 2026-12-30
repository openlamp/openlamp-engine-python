#!/usr/bin/env python3
"""What the engine needs from the computer it runs on: log, port, proxy, clean stop.
Run:  python3 test_engine_host.py"""
import http.server, os, signal, subprocess, sys, tempfile, threading, time, unittest
from unittest import mock

import engine_testkit as kit

DAEMON = """
import importlib.util, sys
sys.path.insert(0, {root!r})
import engine_testkit as kit
kit.load_engine()                       # tinytuya stub if needed
spec = importlib.util.spec_from_file_location("daemon", {root!r} + "/daemon.py")
daemon = importlib.util.module_from_spec(spec); spec.loader.exec_module(daemon)
daemon.engine.API_PORT, daemon.engine.LOGFILE = {port}, {log!r}
daemon.main()
"""


APP = """
import atexit, ctypes, signal, socket, sys, time
from unittest import mock
sys.path.insert(0, {root!r})
import engine_testkit as kit
kit.load_engine()                       # tinytuya stub if needed

class Icon:
    def __init__(self, *a, **k): pass
    def run(self):
        if {tray!r} == "GTK":           # its loop runs handlers, with a wakeup fd of its own
            ear, bell = socket.socketpair(); bell.setblocking(False)
            signal.set_wakeup_fd(bell.fileno())
            print("tray", flush=True)
            while True: time.sleep(0.05)
        # Cocoa: the main thread never leaves native code
        libc, mutex = ctypes.CDLL(None), ctypes.create_string_buffer(256)
        libc.pthread_mutex_init(mutex, None)
        libc.pthread_mutex_lock(mutex)
        print("tray", flush=True)
        libc.pthread_mutex_lock(mutex)
        print("the main thread came back", flush=True)

sys.modules.update(pystray=mock.MagicMock(Icon=Icon), PIL=mock.MagicMock(), rtmidi=mock.MagicMock())
import app
load = app._load
def _load(name):
    mod = load(name)
    if name == "engine":
        mod.API_PORT, mod.LOGFILE = {port}, {log!r}
    else:
        mod.load_cfg, mod.start_bridge = lambda: dict(port_name="x"), lambda cfg: (None, mock.Mock(), None)
    return mod
app._load = _load
atexit.register(print, "clean", flush=True)
app.main()
"""


class Host(unittest.TestCase):
    def daemon(self, engine, workdir, code=DAEMON, **more):
        code = code.format(root=kit.ROOT, port=engine.API_PORT, log=workdir + "/engine.log", **more)
        p = subprocess.Popen([sys.executable, "-W", "ignore", "-c", code], text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             env=dict(os.environ, OPENLAMP_LAMPS_DIR=workdir))
        self.addCleanup(lambda: (p.kill(), p.communicate()))
        return p

    def test_the_log_does_not_grow_without_end(self):
        with tempfile.TemporaryDirectory() as home:
            engine = kit.load_engine({"lamps": []})
            engine.LOGFILE, engine.LOG_MAX = home + "/engine.log", 1000
            for i in range(500):
                engine.log("line", i)
            sizes = [os.path.getsize(os.path.join(home, f)) for f in sorted(os.listdir(home))]
            self.assertEqual(len(sizes), 2)
            self.assertLess(max(sizes), 1100)
            with open(engine.LOGFILE) as now, open(engine.LOGFILE + ".1") as before:
                self.assertIn("line 499\n", (before.read() + now.read())[-20:])

    def test_the_log_is_written_on_any_system(self):
        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": home, "USERPROFILE": home, "LOCALAPPDATA": home, "XDG_STATE_HOME": ""}
            with mock.patch.dict(os.environ, env):
                engine = kit.load_engine({"lamps": []})
                path = engine._default_log()
                self.assertTrue(path.startswith(home), path)
                engine.LOGFILE = path
                engine.log("hello")
                self.assertIn("hello", open(path).read())
                deck = os.path.join(home, "Library", "Logs", "ElgatoStreamDeck")
                os.makedirs(deck)                # with Stream Deck: where it has always been
                self.assertEqual(engine._default_log(),
                                 os.path.join(deck, "com.openlamp.lamps.log"))

    def test_the_debug_log_has_a_folder_too(self):
        engine = kit.load_engine({"lamps": []})
        with tempfile.TemporaryDirectory() as home:
            engine.LOGFILE = os.path.join(home, "new", "engine.log")
            engine.tinytuya = mock.Mock()
            with mock.patch("logging.basicConfig") as basic:
                engine._maybe_enable_driver_debug({"debug": True})
            self.assertEqual(basic.call_args[1]["filename"],
                             os.path.join(home, "new", "engine-debug.log"))
            self.assertTrue(os.path.isdir(os.path.join(home, "new")))

    def test_lamps_are_reached_without_the_proxy(self):
        seen = []

        class Proxy(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.path); self.send_error(502)
            do_POST = do_GET

            def log_message(self, *a):
                pass

        proxy = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
        threading.Thread(target=proxy.serve_forever, daemon=True).start()
        self.addCleanup(proxy.server_close)
        self.addCleanup(proxy.shutdown)
        url = "http://127.0.0.1:%d" % proxy.server_address[1]
        import urllib.request
        with mock.patch.dict(os.environ, {"http_proxy": url, "no_proxy": "", "NO_PROXY": ""}), \
                mock.patch.object(urllib.request, "_opener", None):      # (it keeps the proxies)
            lamp = kit.FakeWled()
            eng = kit.start(lamp)
            eng.dispatch("rouge", {})
            kit.settle(eng)
        self.assertEqual((seen, len(lamp.posts)), ([], 1))

    def test_a_second_engine_is_refused(self):
        eng = kit.start(kit.FakeWled())
        self.assertTrue(kit.wait_until(eng.module.api_in_use))
        with tempfile.TemporaryDirectory() as workdir:
            p = self.daemon(eng.module, self.folder(workdir))
            out, err = p.communicate(timeout=20)
        self.assertEqual(p.returncode, 1, err)
        self.assertIn("already running", err)

    def folder(self, path, config='{"lamps": [], "discover": false}'):
        with open(os.path.join(kit.ROOT, "lamp.py")) as src, open(path + "/lamp.py", "w") as dst:
            dst.write(src.read())
        with open(path + "/tuya-lamps.json", "w") as f:
            f.write(config)
        return path

    @unittest.skipIf(os.name == "nt", "no SIGTERM")
    def test_the_app_stops_from_within_its_tray(self):
        engine = kit.load_engine({"lamps": []})      # for a free port
        for tray in ("Cocoa", "GTK"):
            with self.subTest(tray), tempfile.TemporaryDirectory() as workdir:
                p = self.daemon(engine, self.folder(workdir), APP, tray=tray)
                self.assertEqual(p.stdout.readline(), "tray\n")
                p.send_signal(signal.SIGTERM)
                self.assertEqual((p.wait(5), p.stdout.read()), (0, "clean\n"))

    @unittest.skipIf(os.name == "nt", "no SIGTERM")
    def test_beatsync_stops_with_the_engine(self):
        engine = kit.load_engine({"lamps": []})      # for a free port
        with tempfile.TemporaryDirectory() as workdir:
            pid = workdir + "/pid"
            beat = "import os,time; open(%r,'w').write(str(os.getpid())); time.sleep(60)" % pid
            self.folder(workdir, __import__("json").dumps(
                {"lamps": [], "discover": False, "beat": {"cmd": [sys.executable, "-c", beat]}}))
            p = self.daemon(engine, workdir)
            self.assertTrue(kit.wait_until(engine.api_in_use))
            engine._http.open("http://127.0.0.1:%d/cmd?c=beat:on" % engine.API_PORT, timeout=5).read()
            self.assertTrue(kit.wait_until(lambda: os.path.exists(pid) and open(pid).read()))
            helper = int(open(pid).read())
            os.kill(helper, 0)                       # it is alive
            p.send_signal(signal.SIGTERM)
            self.assertEqual(p.wait(10), 0)
            with self.assertRaises(ProcessLookupError):
                try:
                    os.kill(helper, 0)
                except ProcessLookupError:
                    raise
                else:
                    os.kill(helper, signal.SIGKILL)


class Notify(unittest.TestCase):
    def test_a_fader_does_not_flood_the_frontend(self):
        eng = kit.start(kit.FakeWled())
        calls, threads = [], threading.active_count()
        eng.on_change = lambda: calls.append(eng.lamps[0].bri)
        for i in range(100):
            eng.dispatch("bri:%d" % (i + 1), {})
        self.assertLess(threading.active_count(), threads + 3)
        self.assertTrue(kit.wait_until(lambda: calls and calls[-1] == 100, 6))
        time.sleep(1.8)
        self.assertLessEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
