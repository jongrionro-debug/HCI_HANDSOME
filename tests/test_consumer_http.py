"""Local HTTP integration; no browser clicks or external/provider connections."""

from copy import deepcopy
import http.client
import json
from pathlib import Path
import threading
import time
import unittest

from stylemate_memory.consumer import make_server
from stylemate_memory.app import ConsumerService
from tests.test_consumer_service import ServiceFixture, PNG


class ConsumerHttpTests(ServiceFixture):
    def setUp(self):
        super().setUp()
        self.server = make_server(self.service, 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            return response.status, response.read(), dict(response.getheaders())
        finally:
            connection.close()

    def post(self, command):
        code, data, _ = self.request("POST", "/api/command", json.dumps(command), {"Content-Type": "application/json"})
        return code, json.loads(data)

    def test_packaged_entry_http_transport_and_no_arbitrary_file_routes(self):
        code, html, headers = self.request("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(b'data-adapter="http"', html)
        self.assertIn(b"consumer-http.js", html)
        self.assertNotIn(b'data-adapter="fixture"', html)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        for path in ("/consumer-http.js", "/consumer.js", "/consumer.css"):
            self.assertEqual(self.request("GET", path)[0], 200)
        for path in ("/../pyproject.toml", "/api/inspect", "/api/state?user_id=alice", "/api/state?path=/etc/passwd",
                     "/api/state?request_id=a&request_id=b", "/consumer-fixture.js"):
            self.assertIn(self.request("GET", path)[0], (400, 404))

    def test_host_origin_json_size_duplicate_fields_and_nonfinite_values(self):
        self.assertEqual(self.request("GET", "/api/state", headers={"Host": "outside.invalid"})[0], 403)
        self.assertEqual(self.request("GET", "/api/state", headers={"Origin": "https://outside.invalid"})[0], 403)
        self.assertEqual(self.request("POST", "/api/command", "{}", {"Content-Type": "text/plain"})[0], 415)
        for body in ('{"a":1,"a":2}', '{"number":NaN}', '{"number":Infinity}', '[]', '{"action":{"op":[]}}', ' ' * 24001):
            with self.subTest(body=body[:50]):
                self.assertEqual(self.request("POST", "/api/command", body, {"Content-Type": "application/json"})[0], 400)

    def test_actual_commands_state_image_version_and_trusted_owner(self):
        command = {"contract_version": "lumi-memory-v1", "command_id": "http-start", "request_id": None, "expected": None,
                   "action": {"op": "start_request", "mode": "shopping", "timezone": "UTC",
                              "targets": [{"target_id": "pants", "garment_type": "Pants"}], "text": "네이비가 좋아요"}}
        code, result = self.post(command)
        self.assertEqual(code, 202, result)
        self.service.wait_idle()
        self.review("confirm_content")
        self.send({"op": "explore"})
        self.service.wait_idle()
        code, data, _ = self.request("GET", "/api/state")
        state = json.loads(data)
        self.assertEqual(code, 200)
        self.assertTrue(state["cards"], state)
        card = state["cards"][0]
        code, data, headers = self.request("GET", card["image_url"])
        self.assertEqual((code, data, headers["Content-Type"]), (200, PNG, "image/png"))
        self.assertEqual(self.request("GET", f"/api/images/{card['image_id']}?version=999")[0], 409)
        for path in ("/api/images/../memory.sqlite3?version=1", "/api/images/%2e%2e%2fmemory.sqlite3?version=1"):
            self.assertEqual(self.request("GET", path)[0], 400)
        forged = deepcopy(command)
        forged["user_id"] = "another-user"
        self.assertEqual(self.post(forged)[0], 400)
        self.assertNotIn("synthetic-user", json.dumps(state))
        # A symlink cannot turn the permitted ID route into an arbitrary file read.
        image = self.images / f"{card['product_id']}.png"
        image.unlink()
        image.symlink_to(Path(__file__).resolve())
        code, data, _ = self.request("GET", card["image_url"])
        self.assertIn(code, (400, 404))
        self.assertNotIn(b"ServiceFixture", data)


class MultiUserHttpTests(ServiceFixture):
    """LUMI_MULTI_USER: each visitor name has its own conversations; images and catalog stay shared."""

    def setUp(self):
        super().setUp()
        from urllib.parse import quote
        from stylemate_memory.consumer import UserHub
        self.quote = quote
        self.opened = []

        def factory(key):
            service = ConsumerService(self.root / f"user-{key}.sqlite3", self.root / "catalog.sqlite3", self.gateway,
                                      user_id=f"lumi-{key}", image_root=self.images, clock=lambda: self.now)
            self.opened.append(key)
            return service
        self.clock = [0.0]
        self.hub = UserHub(factory, idle=60, limit=2, clock=lambda: self.clock[0])
        self.addCleanup(self.hub.close)
        self.server = make_server(self.service, 0, self.hub)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)

    stop_server = ConsumerHttpTests.stop_server
    request = ConsumerHttpTests.request

    def as_user(self, name):
        return {"X-Lumi-User": self.quote(name)}

    def start_as(self, name, text):
        command = {"contract_version": "lumi-memory-v1", "command_id": f"start-{name}", "request_id": None, "expected": None,
                   "action": {"op": "start_request", "mode": "shopping", "timezone": "UTC",
                              "targets": [{"target_id": "pants", "garment_type": "Pants"}], "text": text}}
        code, data, _ = self.request("POST", "/api/command", json.dumps(command),
                                     {"Content-Type": "application/json", **self.as_user(name)})
        return code, json.loads(data)

    def requests_of(self, name):
        code, data, _ = self.request("GET", "/api/state", headers=self.as_user(name))
        self.assertEqual(code, 200, data)
        return [r["id"] for r in json.loads(data)["requests"]]

    def test_names_get_separate_conversations_and_the_entry_asks_for_a_name(self):
        code, html, _ = self.request("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(b'data-multi-user="on"', html)
        self.assertEqual(self.start_as("김재현", "네이비가 좋아요")[0], 202)
        self.assertEqual(self.start_as("노종현", "베이지가 좋아요")[0], 202)
        mine, theirs = self.requests_of("김재현"), self.requests_of("노종현")
        self.assertEqual((len(mine), len(theirs)), (1, 1))
        self.assertNotEqual(mine, theirs)
        # The same name (spacing and case aside) reopens the same conversations; the single tester sees none.
        self.assertEqual(self.requests_of(" 김재현 "), mine)
        self.assertEqual(self.service.state()["requests"], [])
        for headers in ({}, {"X-Lumi-User": ""}, self.as_user("가" * 21), self.as_user("a\x07b")):
            with self.subTest(headers=headers):
                self.assertEqual(self.request("GET", "/api/state", headers=headers)[0], 400)

    def test_idle_and_overflow_services_close_but_keep_their_conversations(self):
        self.start_as("하나", "네이비가 좋아요")
        first = self.requests_of("하나")
        self.requests_of("둘")
        self.requests_of("셋")  # limit 2: the least recently used idle one closes
        self.assertEqual(len(self.hub._open), 2)
        self.clock[0] = 120  # every other service is now idle and closes on the next visit
        self.assertEqual(self.requests_of("하나"), first)
        self.assertEqual(len(self.hub._open), 1)


class StubService:
    def __init__(self, device):
        self.device, self._jobs, self.closed = device, {}, False

    def state(self, request_id=None):
        return {"device": self.device}

    def close(self):
        self.closed = True


class LanModeTests(unittest.TestCase):
    """--lan: phones on the same Wi-Fi reach the server, each with its own session; public hosts stay out."""

    def setUp(self):
        from stylemate_memory.consumer import DevicePool
        self.opened = []
        def open_device(device):
            self.opened.append(StubService(device))
            return self.opened[-1]
        self.pool = DevicePool(open_device, limit=2)
        self.server = make_server(self.pool, 0, lan=True)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)

    def get(self, path, host=None, cookie=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        headers = {"Host": host or f"192.168.0.7:{self.server.server_port}"}
        if cookie:
            headers["Cookie"] = cookie
        try:
            connection.request("GET", path, headers=headers)
            response = connection.getresponse()
            return response.status, response.read(), response.getheader("Set-Cookie")
        finally:
            connection.close()

    def phone(self):
        code, _, cookie = self.get("/")
        self.assertEqual(code, 200)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        return cookie.split(";", 1)[0]

    def test_each_phone_gets_its_own_session(self):
        a, b = self.phone(), self.phone()
        self.assertNotEqual(a, b)
        seen_a = json.loads(self.get("/api/state", cookie=a)[1])["device"]
        seen_b = json.loads(self.get("/api/state", cookie=b)[1])["device"]
        self.assertNotEqual(seen_a, seen_b)
        self.assertEqual(json.loads(self.get("/api/state", cookie=a)[1])["device"], seen_a)
        self.assertEqual(self.get("/", cookie=a)[2], None)  # a known phone keeps its id
        self.assertEqual(self.get("/api/state")[0], 409)  # no cookie: open the start page first

    def test_private_hosts_only(self):
        port = self.server.server_port
        for host in (f"10.0.0.3:{port}", f"172.20.1.1:{port}", f"my-mac.local:{port}", f"127.0.0.1:{port}"):
            self.assertEqual(self.get("/", host=host)[0], 200, host)
        for host in (f"8.8.8.8:{port}", f"evil.example:{port}", "192.168.0.7:1", "192.168.0.7"):
            self.assertEqual(self.get("/", host=host)[0], 403, host)

    def test_oldest_idle_session_makes_room(self):
        a, b, c = self.phone(), self.phone(), self.phone()
        self.get("/api/state", cookie=a)
        self.get("/api/state", cookie=b)
        self.opened[1]._jobs["busy"] = "x"
        self.get("/api/state", cookie=c)  # a is idle and oldest
        deadline = time.monotonic() + 2
        while not self.opened[0].closed and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.opened[0].closed)
        self.opened[2]._jobs["busy"] = "x"
        self.assertEqual(self.get("/api/state", cookie=a)[0], 503)  # everyone busy: try again later

    def test_loopback_server_is_unchanged(self):
        self.assertFalse(make_server.__kwdefaults__["lan"])

    def test_many_phones_loading_at_once_are_not_dropped(self):
        # the default backlog of 5 reset asset and /api/talk connections when a few phones opened the page together
        self.assertGreaterEqual(self.server.request_queue_size, 64)
        results = []
        def load():
            results.append(self.get("/")[0])
        threads = [threading.Thread(target=load) for _ in range(40)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(5)
        self.assertEqual(results.count(200), 40)
