#!/usr/bin/env python3
"""Finding a lamp on the network, with the tools of each OS.   Run:  python3 test_lamp_network.py

The outputs below are samples of what the tools print; nothing is sent on the network."""
import os, sys, types, unittest
from unittest import mock

sys.modules.setdefault("tinytuya", types.ModuleType("tinytuya"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lamp  # noqa: E402

MACOS = {"ifconfig": """lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
\tinet 127.0.0.1 netmask 0xff000000
en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tinet 192.168.8.20 netmask 0xffffff00 broadcast 192.168.8.255
en7: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tinet 169.254.10.2 netmask 0xffff0000 broadcast 169.254.255.255
""", "arp": """? (192.168.8.1) at 94:83:c4:0:11:22 on en0 ifscope [ethernet]
? (192.168.8.50) at a:bb:c:dd:ee:f on en0 ifscope [ethernet]
? (192.168.8.51) at (incomplete) on en0 ifscope [ethernet]
"""}
LINUX = {"ip -4": """1: lo    inet 127.0.0.1/8 scope host lo
2: wlan0    inet 192.168.8.20/24 brd 192.168.8.255 scope global dynamic wlan0
""", "ip neigh": """192.168.8.1 dev wlan0 lladdr 94:83:c4:00:11:22 REACHABLE
192.168.8.50 dev wlan0 lladdr 0a:bb:0c:dd:ee:0f STALE
192.168.8.51 dev wlan0  FAILED
"""}
WINDOWS = {"ipconfig": """Carte r\u00e9seau sans fil Wi-Fi :
   Adresse IPv6 de liaison locale. . . . .: fe80::1c2d:3e4f:5a6b:7c8d%12
   Adresse IPv4. . . . . . . . . . . . . .: 192.168.8.20
   Masque de sous-r\u00e9seau. . . . . . . . . : 255.255.255.0
   Passerelle par d\u00e9faut. . . . . . . . . : 192.168.8.1
""", "arp": """Interface : 192.168.8.20 --- 0xc
  Adresse Internet      Adresse physique      Type
  192.168.8.1           94-83-c4-00-11-22     dynamique
  192.168.8.50          0a-bb-0c-dd-ee-0f     dynamique
"""}


class Network(unittest.TestCase):
    def tools(self, outputs):
        """This machine has only these tools."""
        def output(*cmd):
            return next((text for name, text in outputs.items()
                         if " ".join(cmd).startswith(name)), "")
        patch = mock.patch.object(lamp, "_output", output)
        patch.start()
        self.addCleanup(patch.stop)

    def test_every_os_gives_the_subnet_and_the_lamp(self):
        for name, outputs in (("macOS", MACOS), ("Linux", LINUX), ("Windows", WINDOWS)):
            with self.subTest(name), mock.patch.object(lamp, "sweep") as sweep:
                self.tools(outputs)
                lamp._swept.clear()
                self.assertEqual(lamp.local_subnets(), ["192.168.8"])
                for mac in ("0a:bb:0c:dd:ee:0f", "0A-BB-0C-DD-EE-0F", "0abb0cddee0f"):
                    self.assertEqual(lamp.find_ip_any_subnet(mac), "192.168.8.50")
                self.assertIsNone(lamp.find_ip_any_subnet("0a:bb:0c:dd:ee:00"))
                sweep.assert_called_once_with("192.168.8")

    def test_a_wrong_mac_is_not_found_and_costs_no_sweep(self):
        self.tools(LINUX)
        lamp._swept.clear()
        with mock.patch.object(lamp, "sweep") as sweep:
            for mac in ("", None, "unknown", "0a:bb:0c", "0a:bb:0c:dd:ee:zz"):
                self.assertIsNone(lamp.find_ip_any_subnet(mac))
            sweep.assert_not_called()

    def test_a_machine_without_any_of_these_tools(self):
        with mock.patch.dict(os.environ, {"PATH": ""}):
            self.assertIsInstance(lamp.local_subnets(), list)
            self.assertIsInstance(lamp.arp_table(), dict)

    def test_the_sweep_without_ping_still_reaches_every_address(self):
        with mock.patch.object(lamp.subprocess, "Popen", side_effect=FileNotFoundError), \
                mock.patch("socket.socket") as sock, \
                mock.patch("time.sleep"):
            sendto = sock.return_value.__enter__.return_value.sendto
            sendto.side_effect = [OSError("no route")] + [0] * 253
            lamp.sweep("192.168.8")
        self.assertEqual([call.args[1][0] for call in sendto.call_args_list],
                         ["192.168.8.%d" % i for i in range(1, 255)])

    def test_ping_waits_one_second_on_each_os(self):
        for system, platform, option in (("posix", "darwin", "-t1"), ("posix", "linux", "-W1"),
                                         ("nt", "win32", "1000")):
            with self.subTest(platform), mock.patch.object(lamp.subprocess, "Popen") as popen, \
                    mock.patch.object(lamp.sys, "platform", platform), \
                    mock.patch.object(lamp.os, "name", system):
                lamp.sweep("192.168.8")
                self.assertEqual(popen.call_count, 254)
                self.assertIn(option, popen.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
