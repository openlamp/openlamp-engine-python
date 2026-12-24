#!/usr/bin/env python3
"""lamp-doctor.sh tells the lamps that answer from the others, with a pretend router.
Run:  python3 test_lamp_doctor.py"""
import json, os, shutil, socket, subprocess, tempfile, unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lamp-doctor.sh")
ROUTER = {"host": "192.0.2.1", "ssh_key": "~/.ssh/none", "ssid": "stage"}


@unittest.skipUnless(os.path.exists("/usr/bin/python3"), "the script needs /usr/bin/python3")
class Doctor(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.up = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(self.up.close)
        with socket.create_server(("127.0.0.1", 0)) as closed:
            self.down = closed.getsockname()[1]
        for name, code in (("ping", "exit 0"), ("networksetup", "exit 0"),
                           ("ssh", "echo AA:BB:CC:DD:EE:01 -50 dBm")):      # the lamps on its Wi-Fi
            self.file("bin/" + name, "#!/bin/sh\n%s\n" % code, 0o755)

    def file(self, name, text, mode=0o644):
        path = os.path.join(self.folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        os.chmod(path, mode)
        return path

    def run_it(self, *lamps, script=SCRIPT, **env):
        self.file("it's here/tuya-lamps.json", json.dumps({"router": ROUTER, "lamps": lamps}))
        env = {"OPENLAMP_LAMPS_DIR": self.folder + "/it's here", **env}
        p = subprocess.run(["sh", script], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30,
                           env={**os.environ, "PATH": self.folder + "/bin:" + os.environ["PATH"], **env})
        out = p.stdout.decode("utf-8")
        return p.returncode, out[out.index("cause 3"):] if "cause 3" in out else out

    def wled(self, port, **more):
        return {"name": "Desk Lamp", "type": "wled", "host": "127.0.0.1:%d" % port, **more}

    def test_a_wled_lamp_that_answers_is_fine(self):
        for mac in ({}, {"mac": "aa:bb:cc:dd:ee:01"}):
            code, out = self.run_it(self.wled(self.up.getsockname()[1], **mac))
            self.assertEqual((code, "\u2705 Desk Lamp" in out), (0, True), out)

    def test_a_wled_lamp_that_does_not_is_reported(self):
        for mac, said in ((None, "ne r\u00e9pond pas"), ("aabbccddee01", "associ\u00e9e mais port"),
                          ("aa:bb:cc:dd:ee:02", "absente du Wi-Fi")):
            code, out = self.run_it(self.wled(self.down, mac=mac))
            self.assertEqual((code, said in out, "\u2705" in out), (1, True, False), out)

    def test_every_lamp_is_looked_at(self):
        tuya = {"name": "L2", "mac": "aa-bb-cc-dd-ee-01", "last": "127.0.0", "ips": {"127.0.0": "127.0.0.1"}}
        code, out = self.run_it(self.wled(self.down), tuya, self.wled(self.up.getsockname()[1]))
        self.assertEqual((code, out.count("Desk Lamp"), out.count("L2")), (1, 2, 1), out)

    def test_the_config_next_to_the_script_is_the_default(self):
        shutil.copy(SCRIPT, self.folder + "/it's here.sh")
        os.makedirs(self.folder + "/it's here")
        os.replace(self.folder + "/it's here.sh", self.folder + "/it's here/lamp-doctor.sh")
        code, out = self.run_it(self.wled(self.up.getsockname()[1]), OPENLAMP_LAMPS_DIR="",
                                script=self.folder + "/it's here/lamp-doctor.sh")
        self.assertEqual(code, 0, out)


if __name__ == "__main__":
    unittest.main()
