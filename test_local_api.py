#!/usr/bin/env python3
"""The local API answers local tools, not web pages.   Run:  python3 test_local_api.py"""
import http.client, unittest, urllib.request

import engine_testkit as kit

PATCH = '{"bri":10}'


class LocalApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lamp = kit.FakeWled()
        cls.eng = kit.start(cls.lamp)
        cls.port = cls.eng.module.API_PORT

    @classmethod
    def tearDownClass(cls):
        cls.lamp.close()

    def ask(self, method, path, body=None, **headers):
        """(HTTP status, did the lamp receive something?)"""
        self.lamp.posts.clear()
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request(method, path, body, {k.replace("_", "-"): v for k, v in headers.items()})
        status = c.getresponse().status
        c.close()
        kit.settle(self.eng)
        return status, bool(self.lamp.posts)

    def test_a_web_page_is_refused(self):
        page = "https://example.com"
        rebound = "example.com:%d" % self.port                   # a name that points to 127.0.0.1
        for request in (
            dict(method="GET", path="/cmd?c=rouge", Sec_Fetch_Site="cross-site"),            # <img>
            dict(method="GET", path="/cmd?c=rouge", Sec_Fetch_Site="same-site"),  # another local port
            dict(method="GET", path="/cmd?c=rouge", Sec_Fetch_Site="none"),
            dict(method="GET", path="/cmd?c=rouge", Host=rebound),
            dict(method="GET", path="/status", Host=rebound, Sec_Fetch_Site="same-origin"),
            dict(method="POST", path="/json/state", body=PATCH, Origin=page, Content_Type="text/plain"),
            dict(method="POST", path="/json/state", body=PATCH, Origin="null"),
            dict(method="POST", path="/json/state", body=PATCH, Origin="http://" + rebound, Host=rebound),
        ):
            with self.subTest(**request):
                self.assertEqual(self.ask(**request), (403, False))

    def test_local_tools_are_served(self):
        for request in (
            dict(method="GET", path="/cmd?c=rouge"),
            dict(method="GET", path="/cmd?c=rouge", Host="localhost:%d" % self.port),
            dict(method="POST", path="/json/state", body=PATCH),
            dict(method="POST", path="/json/state", body=PATCH,
                 Content_Type="application/x-www-form-urlencoded"),                    # curl -d
        ):
            with self.subTest(**request):
                self.assertEqual(self.ask(**request), (200, True))
        for path in ("/status", "/syntax", "/json/state"):       # typed in the address bar
            self.assertEqual(self.ask("GET", path, Sec_Fetch_Site="none")[0], 200)

    def test_urllib_is_served(self):                             # lamp.py, midi.py, beatsync
        url = "http://127.0.0.1:%d" % self.port
        with urllib.request.urlopen(url + "/cmd?c=vert", timeout=5) as r:
            self.assertEqual(r.status, 200)
        with urllib.request.urlopen(urllib.request.Request(url + "/json/state", PATCH.encode()), timeout=5) as r:
            self.assertEqual(r.status, 200)


if __name__ == "__main__":
    unittest.main()
