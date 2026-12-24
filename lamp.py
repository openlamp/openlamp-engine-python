#!/usr/bin/env python3
"""lamp.py - local control of WLED and Tuya lamps. Changing the COLOR does not touch
brightness; brightness presets are separate.
  lamp.py <color>     -> change color, keep current brightness
  lamp.py <preset>    -> lueur | veilleuse | tamise | moyen | fort | max
  lamp.py bri:<1-100> -> exact brightness (keep color)
  lamp.py on | off
Colors (Kelly, most-differentiable first): jaune violet orange bleuclair rouge vert rose bleu
Multi-network: if the known IP stops answering, the lamp is re-found by its MAC (ARP)
across every active subnet of the machine (e.g. a home LAN plus a separate stage/travel router).
If the OpenLamp daemon is running it holds the single local connection each Tuya lamp
allows, so this CLI routes through the plugin's local API; otherwise it drives directly.
Anything else the daemon understands (snap:MyLook, scene:..., flash:rouge) passes as is.
Exit status: 0 = every lamp done (or, through the daemon, command accepted and every lamp
online), 1 = a lamp not reached, or a bad command or config.
Callable from Bome: Program Change -> Execute file -> lamp.py <action>.
"""
import copy, errno, sys, os, re, json, subprocess, tempfile, threading
import http.client, urllib.error, urllib.parse, urllib.request
# tinytuya is imported in _try(): only a Tuya lamp driven directly needs it.

# config lookup (CLI only; the plugin has its own discovery in engine.py):
#   1) $OPENLAMP_LAMPS  2) ~/.config/openlamp/tuya-lamps.json  3) next to this script
_STD_CFG = os.path.expanduser("~/.config/openlamp/tuya-lamps.json")
CONFIG = (os.environ.get("OPENLAMP_LAMPS")
          or (_STD_CFG if os.path.isfile(_STD_CFG)
              else os.path.join(os.path.dirname(os.path.abspath(__file__)), "tuya-lamps.json")))
COLORS = {"jaune":(255,210,0),"violet":(150,70,170),"orange":(255,125,0),
          "bleuclair":(130,195,255),"rouge":(230,0,40),"vert":(0,200,80),
          "rose":(255,130,170),"bleu":(0,100,200)}
PALIERS = {"lueur":1, "veilleuse":10, "tamise":30, "moyen":55, "fort":80, "max":100}

API = "http://127.0.0.1:8377"    # the daemon's local API
# The daemon and the lamps are local: never go through a system or environment proxy.
_http = urllib.request.build_opener(urllib.request.ProxyHandler({}))

def norm_mac(s):
    return ":".join(str(int(o,16)) for o in s.lower().split(":"))

def local_subnets():
    # Every /24 of the machine's active interfaces: a lamp may sit on the home LAN
    # or, away, on a separate travel-router subnet. Scanning only the last known
    # subnet missed the lamp whenever it switched networks.
    out = subprocess.run(["ifconfig"], capture_output=True, text=True).stdout
    nets = []
    for m in re.finditer(r"inet (\d+\.\d+\.\d+)\.\d+", out):
        p = m.group(1)
        if p not in nets and not p.startswith("127.") and not p.startswith("169.254"):
            nets.append(p)
    return nets

_swept = set()   # subnets already scanned this run — 2 lamps don't rescan twice
_sweep_lock = threading.Lock()  # 2 fallback threads: one scans, the other waits

def find_ip_by_mac(mac, subnet):
    with _sweep_lock:
        if subnet not in _swept:
            _swept.add(subnet)
            ps = [subprocess.Popen(["ping","-c1","-t1","%s.%d"%(subnet,i)],
                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for i in range(1,255)]
            for p in ps: p.wait()
    out = subprocess.run(["arp","-an"], capture_output=True, text=True).stdout
    t = norm_mac(mac)
    for ln in out.splitlines():
        m = re.search(r"at ([0-9a-f:]+)", ln.lower())
        ipm = re.search(r"\((\d+\.\d+\.\d+\.\d+)\)", ln)
        if m and ipm and norm_mac(m.group(1)) == t:
            return ipm.group(1)
    return None

def find_ip_any_subnet(mac):
    for sn in local_subnets():
        ip = find_ip_by_mac(mac, sn)
        if ip: return ip
    return None

def scale(rgb, pct):
    # scale brightness (V = max(r,g,b)/255) to the wanted percent, keeping hue+sat
    mx = max(rgb) or 1
    f = (255.0 * pct / 100.0) / mx
    return tuple(max(0, min(255, round(c*f))) for c in rgb)

def cur_bri_pct(dps):
    # current brightness 0-100: in color mode = V of colour_data (DP24, HHHHSSSSVVVV, 0-1000)
    mode = dps.get('21', 'colour')
    cd = dps.get('24', '')
    if mode in ('colour','color') and len(cd) >= 12:
        try: return max(1, min(100, round(int(cd[8:12],16)/10.0)))
        except Exception: pass
    if dps.get('22') is not None:
        try: return max(1, min(100, round(int(dps['22'])/10.0)))
        except Exception: pass
    return 60

def brightness(action):
    """The percentage a brightness action asks for; None when it is not one."""
    if action in PALIERS:
        return PALIERS[action]
    if re.fullmatch(r"bri:\d+", action):
        return max(1, min(100, int(action[4:])))
    return None

def known(action):
    """Can this script do it without the daemon?"""
    return action in ("on", "off") or action in COLORS or brightness(action) is not None

def apply(bulb, action, state):
    if not known(action):                                 # before touching the lamp
        raise SystemExit("unknown action: " + action)
    if action == "off": return bulb.turn_off()
    if action == "on":  return bulb.turn_on()
    bulb.turn_on()
    st = bulb.status()
    dps = st.get('dps', {}) if isinstance(st, dict) else {}
    if action in COLORS:                                  # COLOR: keep current brightness
        state["color"] = action
        r,g,b = scale(COLORS[action], cur_bri_pct(dps))
        return bulb.set_colour(r,g,b)
    color = state.get("color", "bleu")                    # BRIGHTNESS: keep color (state)
    r,g,b = scale(COLORS.get(color, COLORS["bleu"]), brightness(action))
    return bulb.set_colour(r,g,b)

def wled_patch(action):
    """The WLED /json/state patch for an action (WLED keeps what a patch leaves out)."""
    if action in ("on", "off"):
        return {"on": action == "on"}
    if action in COLORS:                                  # fx:0: an effect would hide the colour
        return {"on": True, "seg": [{"col": [[*COLORS[action], 0]], "fx": 0}]}
    return {"on": True, "bri": round(brightness(action) * 2.55)}

def control_wled(lamp, action, state):
    patch = wled_patch(action)
    if "segment" in lamp and "seg" in patch:
        patch["seg"][0]["id"] = lamp["segment"]
    if action in COLORS:
        state["color"] = action
    req = urllib.request.Request("http://%s/json/state" % lamp["host"],
                                 data=json.dumps(patch).encode(),
                                 headers={"Content-Type": "application/json"})
    for _pass in (0, 1):                                  # one retry: a transient radio miss
        try:
            with _http.open(req, timeout=3) as r:
                r.read()
            return lamp["host"]
        except Exception: continue
    return None

def _try(lamp, ip, action, state):
    import tinytuya
    b = tinytuya.BulbDevice(lamp["device_id"], ip, lamp["local_key"], version=3.5)
    # short timeouts: a dead IP must fail in ~3 s, not 25 s
    # (tinytuya defaults = 5 s x 5 retries -> 3 min for 2 lamps, unusable live)
    b.set_socketTimeout(3)
    b.set_socketRetryLimit(1)
    r = apply(b, action, state)
    if isinstance(r, dict) and r.get("Error"): raise RuntimeError(r["Error"])
    return ip

def control(lamp, action, state):
    if lamp.get("type") == "wled":
        return control_wled(lamp, action, state)
    import tinytuya  # noqa: F401                         # missing: say so, don't search the network
    lamp["device_id"], lamp["local_key"]                  # same here (KeyError)
    ips = lamp.setdefault("ips", {})
    if lamp.get("ip"):                                    # migrate old single-IP schema
        ips.setdefault(".".join(lamp["ip"].split(".")[:3]), lamp.pop("ip"))
    # 1) known IPs of the Mac's ACTIVE subnets — the last subnet where THIS lamp
    #    answered first ("last" PER LAMP: L1 can be on one subnet while L2 is on another),
    # 2) fallback: MAC rediscovery
    last = lamp.get("last")
    subs = ([last] if last in ips else []) + \
           [s for s in local_subnets() if s in ips and s != last]
    # 2 passes over known IPs: a transient radio miss (lamp Wi-Fi power-save, flaky
    # AP) must not trigger a pointless 20 s rescan
    for _pass in (0, 1):
        for sn in subs:
            try:
                ip = _try(lamp, ips[sn], action, state)
                lamp["last"] = sn
                return ip
            except SystemExit: raise
            except Exception: continue
    ip = find_ip_any_subnet(lamp["mac"])
    if not ip: return None
    try:
        ip = _try(lamp, ip, action, state)
        sn = ".".join(ip.split(".")[:3])
        ips[sn] = ip                                      # remember for next time
        lamp["last"] = sn
        return ip
    except SystemExit: raise
    except Exception: return None

def to_action(args):
    # 2-arg MIDI form: <col|bri> <code>   col=color (index 0-7), bri=brightness 0..127 (0=off,127=max)
    if len(args) >= 2:
        if not re.fullmatch(r"-?\d+", args[1]):
            raise SystemExit("not a number: " + args[1])
        kind, val = args[0].lower(), int(args[1])
        if kind in ("bri","brightness","b"):
            return "off" if val <= 0 else "bri:%d" % max(1, min(100, round(val/127.0*100)))
        if kind in ("col","color","couleur","c"):
            names = list(COLORS.keys())
            return names[max(0, min(len(names)-1, val))]
        raise SystemExit("usage 2 args: lamp.py <col 0-7|bri 0-127>")
    if args[0].startswith("{"):
        return args[0]
    name = re.match("(snap:save:|snap:|scene:|wled:psave:[^:]*:)", args[0], re.I)
    keep = name.end() if name else len(args[0])           # names (snap:MyLook) keep their case
    return args[0][:keep].lower() + args[0][keep:]

def try_plugin_api(action):
    # If the Stream Deck plugin is running it holds the SINGLE local connection each
    # Tuya lamp allows -> go through its front door (API 127.0.0.1, instant via its
    # persistent connections). Otherwise: direct control. Same for Bome or any other
    # frontend: GET /cmd?c=<action>. None = no daemon there; one that fails to answer is
    # still there, and still holds the lamps: driving them as well would only fight it.
    try:
        with _http.open(API + "/cmd?c=" + urllib.parse.quote(action, safe=""), timeout=2) as r:
            body = r.read()
    except urllib.error.HTTPError as e:                   # refused: the reply says what
        body = e.read()
    except urllib.error.URLError:                         # nobody listens
        return None
    except (OSError, http.client.IncompleteRead) as e:
        return {"ok": False, "error": "no answer from the daemon (%s)" % (e or type(e).__name__)}
    except http.client.HTTPException:                     # another program has this port
        return None
    try:
        reply = json.loads(body)
        return reply if isinstance(reply, dict) and "ok" in reply else None    # else not the daemon
    except ValueError:
        return None

def load_config():
    try:
        with open(CONFIG, encoding="utf-8") as f:
            cfg = json.load(f)
        if not (isinstance(cfg, dict) and cfg.get("lamps")):
            raise ValueError('it lists no lamp in "lamps"')
        if not all(isinstance(l, dict) and l.get("name") for l in cfg["lamps"]):
            raise ValueError('each item of "lamps" must be an object with a "name"')
        return cfg
    except FileNotFoundError:
        raise SystemExit("no daemon running, and no config at %s\n"
                         "(set $OPENLAMP_LAMPS, or create it: see the README)" % CONFIG) from None
    except (OSError, ValueError) as e:
        raise SystemExit("cannot use %s: %s" % (CONFIG, e)) from None

def save_config(cfg):
    """Replace the file in one go: it holds the Tuya local keys, and a write cut short
    (or two commands at once) must not leave half of it."""
    path = os.path.realpath(CONFIG)                       # a symlink stays one
    try:
        _replace_file(path, cfg)
    except OSError as e:
        if e.errno not in (errno.EACCES, errno.EPERM, errno.EROFS, errno.EBUSY, errno.EXDEV):
            raise
        with open(path, "w", encoding="utf-8") as f:      # only the file is ours to write: a
            json.dump(cfg, f, indent=2)                   # read-only folder, a file mounted alone

def _replace_file(path, cfg):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tuya-lamps-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        os.chmod(tmp, os.stat(path).st_mode & 0o777)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise

def main():
    args = sys.argv[1:]
    if not args:
        raise SystemExit("usage: lamp.py <couleur|palier|bri:N|on|off>  |  lamp.py <col|bri> <code>")
    action = to_action(args)
    api = try_plugin_api(action)
    if api is not None:
        names = api.get("targets", [])
        told = "OK" if api.get("ok") else "FAILED" if len(names) == 1 else "sent"
        for name in names:
            print("  %s: %s %s (via plugin)" % (name, action, told))
        if not api.get("ok"):
            raise SystemExit(api.get("error") or (1 if len(names) == 1 else
                             "at least one of them is offline" if names else "no lamp did it"))
        return
    if not known(action):
        raise SystemExit("unknown action without the daemon: " + action)
    cfg = load_config()
    before = copy.deepcopy(cfg)
    state = cfg.setdefault("state", {"color": "bleu"})
    # les 2 lampes en parallele : ~2.5 s au lieu de ~5 s en serie — reactivite scene
    results, problems = {}, {}
    def worker(lamp):
        try: results[lamp["name"]] = control(lamp, action, state)
        except KeyError as e: problems[lamp["name"]] = "missing %s in the config" % e
        except Exception as e: problems[lamp["name"]] = str(e)
    ts = [threading.Thread(target=worker, args=(l,)) for l in cfg["lamps"]]
    for t in ts: t.start()
    for t in ts: t.join()
    for lamp in cfg["lamps"]:
        ip = results.get(lamp["name"])
        lamp.pop("_changed", False)
        print("  %s: %s %s" % (lamp["name"], action, ("OK @ "+ip) if ip else "INJOIGNABLE")
              + (" (%s)" % problems[lamp["name"]] if lamp["name"] in problems else ""))
    if cfg != before:
        try: save_config(cfg)
        except OSError as e: print("  config not saved: %s" % e, file=sys.stderr)
    if not all(results.get(lamp["name"]) for lamp in cfg["lamps"]):
        raise SystemExit(1)

if __name__ == "__main__":
    main()
