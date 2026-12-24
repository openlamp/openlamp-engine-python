"""Shared helpers for the engine tests — no lamp, no network, no Tuya install needed.

`load_engine()` imports a private copy of engine.py bound to a throw-away folder
(lamp.py + tuya-lamps.json), and `FakeWled` is a WLED lamp on 127.0.0.1 that applies
what it receives and records it. Nothing here touches your real config or port 8377.
"""
import atexit, copy, http.server, importlib.util, json, os, shutil, socket
import sys, tempfile, threading, time, types

ROOT = os.path.dirname(os.path.abspath(__file__))


def load_engine(config=None, workdir=None):
    """Import engine.py against a temporary OPENLAMP_LAMPS_DIR; returns the module.
    config=None leaves the folder without a tuya-lamps.json."""
    try:
        import tinytuya  # noqa: F401
    except ImportError:
        sys.modules["tinytuya"] = types.ModuleType("tinytuya")
    if workdir is None:
        workdir = tempfile.mkdtemp(prefix="openlamp-test-")
        atexit.register(shutil.rmtree, workdir, ignore_errors=True)
    shutil.copy(os.path.join(ROOT, "lamp.py"), workdir)
    if config is not None:
        with open(os.path.join(workdir, "tuya-lamps.json"), "w") as f:
            json.dump(config, f)
    before = os.environ.get("OPENLAMP_LAMPS_DIR")
    os.environ["OPENLAMP_LAMPS_DIR"] = workdir
    try:
        spec = importlib.util.spec_from_file_location("engine", os.path.join(ROOT, "engine.py"))
        engine = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(engine)
    finally:
        if before is None:
            del os.environ["OPENLAMP_LAMPS_DIR"]
        else:
            os.environ["OPENLAMP_LAMPS_DIR"] = before
    engine.LOGFILE = os.path.join(workdir, "engine.log")
    with socket.socket() as s:                # a free port, never the real 8377
        s.bind(("127.0.0.1", 0))
        engine.API_PORT = s.getsockname()[1]
    return engine


def start(*fakes, **config):
    """An Engine driving these FakeWled lamps (L1, L2…), connected and ready.
    `.module` is the engine module it comes from (LOGFILE, API_PORT…)."""
    lamps = [f.conf("L%d" % (i + 1)) for i, f in enumerate(fakes)]
    engine = load_engine(dict({"lamps": lamps, "discover": False, "greet": False}, **config))
    eng = engine.Engine()
    eng.module = engine
    assert wait_until(lambda: all(l.ok for l in eng.lamps)), "lamps did not connect"
    settle(eng)                                   # connection fully over (state read, greeting)
    return eng


def settle(eng):
    """Wait until every command already queued has reached its lamp."""
    for lamp in eng.lamps:
        done = threading.Event()
        lamp.q.put(("__status__", {}, done))      # FIFO: answered after what precedes it
        assert done.wait(10), "%s is stuck" % lamp.name


def wait_until(condition, timeout=5.0):
    """Poll until condition() is truthy; returns its last value."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = condition()
        if value:
            return value
        time.sleep(0.01)
    return condition()


class FakeWled:
    """The part of WLED's JSON API the engine uses, with WLED's own semantics: a patch
    only changes the fields it names, and a colour without its 4th value has no white."""

    def __init__(self, on=True, bri=128, col=(0, 100, 200, 0), fx=0, info=None, delay=0.0):
        self.state = {"on": on, "bri": bri, "seg": [
            {"id": 0, "col": [list(col), [0, 0, 0, 0], [0, 0, 0, 0]],
             "fx": fx, "sx": 128, "ix": 128, "pal": 0, "cct": 127}]}
        self.info = info or {"ver": "0.15.0", "leds": {"count": 1}, "name": "Fake",
                             "mac": "aabbccddeeff"}
        self.presets = {"0": {}}                  # what /presets.json holds; None = unreadable
        self.posts, self.delay = [], delay
        self.down, self.fail_next = False, 0      # refuse everything / only the next N POSTs
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, body):
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                body = {"/json/info": fake.info, "/json/state": fake.state,
                        "/presets.json": fake.presets}.get(self.path)
                if fake.down or body is None:
                    self.send_error(503); return
                self._json(body)

            def do_POST(self):
                patch = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if fake.down or fake.fail_next:
                    fake.fail_next = max(0, fake.fail_next - 1)
                    self.send_error(503); return
                time.sleep(fake.delay)
                fake.posts.append(patch)
                fake.apply(patch)
                self._json(copy.deepcopy(fake.state) if patch.get("v") else {"success": True})

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.host = "127.0.0.1:%d" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def apply(self, patch):
        if "bri" in patch:
            bri = patch["bri"]
            if isinstance(bri, str):              # "~10" / "~-10" = a step
                bri = max(0, min(255, self.state["bri"] + int(bri[1:])))
            self.state["on"] = bri > 0            # bri:0 = off, last brightness remembered
            self.state["bri"] = bri or self.state["bri"]
        if "on" in patch:
            self.state["on"] = (not self.state["on"]) if patch["on"] == "t" else bool(patch["on"])
        for pos, seg in enumerate(patch.get("seg") or []):
            for zone in self.state["seg"]:
                if zone["id"] != seg.get("id", pos):
                    continue
                for key, value in seg.items():
                    if key == "col":
                        for i, colour in enumerate(value):
                            zone["col"][i] = (list(colour) + [0, 0, 0, 0])[:4]
                    else:
                        zone[key] = value

    def conf(self, name="L1", **extra):
        return dict({"name": name, "type": "wled", "host": self.host}, **extra)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
