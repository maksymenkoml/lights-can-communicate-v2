"""Light Studio opens the virtual bridge's pairing window (fake gateway, no real bridge)."""

import importlib.util
import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

spec = importlib.util.spec_from_file_location(
    "setup_studio_bridge", Path(__file__).resolve().parents[1] / "studio/server.py")
studio = importlib.util.module_from_spec(spec)
spec.loader.exec_module(studio)

TOKEN = "t0k3n" * 9


class FakeGateway:
    """The two gateway routes Light Studio uses; records what it was asked."""

    def __init__(self, name="Lights can communicate"):
        self.name = name
        self.calls = []
        self.link_status = 200
        gateway = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                gateway.calls.append(("GET", self.path, None))
                if self.path == "/probe/status":
                    return self.reply(200, {"name": gateway.name, "lights": []})
                self.reply(404, {})

            def do_POST(self):
                gateway.calls.append(("POST", self.path, self.headers.get("X-Probe-Token")))
                self.rfile.read(int(self.headers.get("Content-Length", "0")))
                if self.path != "/probe/link":
                    return self.reply(404, {})
                if self.link_denied():
                    return self.reply(403, {})
                self.reply(gateway.link_status, {"pairing_window_seconds": 30})

            def link_denied(self):
                return self.headers.get("X-Probe-Token") != TOKEN

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)


class BridgePairingRouteTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="tmp_studio_bridge_")
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        (self.state / "adapter-token").write_text("a" * 48 + "\n")
        (self.state / "probe-token").write_text(TOKEN + "\n")
        self.gateway = FakeGateway()
        self.addCleanup(self.gateway.close)
        self.now = 1000.0
        self.start()

    def start(self, **options):
        options = {"bridge_url": self.gateway.url, "bridge_address": "192.168.1.40",
                   "clock": lambda: self.now, **options}
        server = ThreadingHTTPServer(("127.0.0.1", 0), studio.handler_for(
            self.state / "adapter-token", self.state, **options))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.base = f"http://127.0.0.1:{server.server_port}"

        def close():
            server.shutdown()
            server.server_close()
            thread.join(2)

        self.addCleanup(close)

    def call(self, path, body=None, content_type="application/json", origin=None, data=None):
        if body is not None:
            data = json.dumps(body).encode()
        headers = {"Content-Type": content_type}
        headers["Origin"] = origin or self.base
        request = urllib.request.Request(
            self.base + path, data=data, method="GET" if data is None else "POST",
            headers=headers)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=5) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.read().decode()

    def ask(self, *args, **kwargs):
        status, text = self.call(*args, **kwargs)
        return status, json.loads(text)

    def test_the_status_names_the_bridge_and_has_no_open_window(self):
        status, body = self.ask("/api/bridge")
        self.assertEqual(status, 200)
        self.assertEqual(body, {"name": "Lights can communicate", "ip": "192.168.1.40",
                                "pairing_until": None, "now": 1000.0})

    def test_the_route_presses_the_link_button_with_the_probe_token(self):
        status, body = self.ask("/api/bridge/pairing", {})
        self.assertEqual(status, 200)
        self.assertEqual(body, {"pairing_until": 1030.0, "now": 1000.0})
        self.assertIn(("POST", "/probe/link", TOKEN), self.gateway.calls)
        # The card already has the name and address: the press asks nothing else.
        self.assertEqual([call for call in self.gateway.calls if call[0] == "GET"], [])

    def test_an_open_window_is_kept_when_the_gateway_stops_answering(self):
        self.ask("/api/bridge/pairing", {})
        self.gateway.close()
        self.now = 1010.0
        status, body = self.ask("/api/bridge")
        self.assertEqual(status, 503)
        self.assertEqual(body, {"error": "bridge unavailable", "reason": "unavailable",
                                "ip": "192.168.1.40", "pairing_until": 1030.0,
                                "now": 1010.0})

    def test_the_window_survives_a_reload_and_ends_after_thirty_seconds(self):
        self.ask("/api/bridge/pairing", {})
        self.now = 1010.0
        self.assertEqual(self.ask("/api/bridge")[1]["pairing_until"], 1030.0)
        self.now = 1030.0
        self.assertIsNone(self.ask("/api/bridge")[1]["pairing_until"])

    def test_pressing_again_gives_a_fresh_window(self):
        self.ask("/api/bridge/pairing", {})
        self.now = 1020.0
        status, body = self.ask("/api/bridge/pairing", {})
        self.assertEqual((status, body["pairing_until"]), (200, 1050.0))
        self.assertEqual(sum(call[:2] == ("POST", "/probe/link")
                             for call in self.gateway.calls), 2)

    def test_an_unreachable_gateway_is_a_clear_refusal_and_opens_no_window(self):
        self.gateway.close()
        status, body = self.ask("/api/bridge/pairing", {})
        self.assertEqual((status, body["reason"]), (503, "unavailable"))
        status, body = self.ask("/api/bridge")
        self.assertEqual((status, body["reason"]), (503, "unavailable"))

    def test_a_missing_token_is_reported_and_nothing_is_sent(self):
        (self.state / "probe-token").unlink()
        status, body = self.ask("/api/bridge/pairing", {})
        self.assertEqual((status, body["reason"]), (503, "token"))
        self.assertEqual([call for call in self.gateway.calls if call[0] == "POST"], [])
        # Reading the status needs no token.
        self.assertEqual(self.ask("/api/bridge")[0], 200)

    def test_a_token_the_gateway_refuses_is_reported_as_a_token_problem(self):
        (self.state / "probe-token").write_text("wrong\n")
        status, body = self.ask("/api/bridge/pairing", {})
        self.assertEqual((status, body["reason"]), (503, "token"))
        self.assertIsNone(self.ask("/api/bridge")[1]["pairing_until"])

    def test_a_gateway_failure_opens_no_window(self):
        self.gateway.link_status = 500
        status, body = self.ask("/api/bridge/pairing", {})
        self.assertEqual((status, body["reason"]), (503, "unavailable"))
        self.gateway.link_status = 200
        self.assertIsNone(self.ask("/api/bridge")[1]["pairing_until"])

    def test_the_token_is_never_returned(self):
        texts = [self.call("/api/bridge")[1], self.call("/api/bridge/pairing", {})[1]]
        (self.state / "probe-token").write_text("wrong-" + TOKEN + "\n")
        texts.append(self.call("/api/bridge/pairing", {})[1])
        self.gateway.close()
        texts.append(self.call("/api/bridge/pairing", {})[1])
        for text in texts:
            self.assertNotIn(TOKEN, text)
        (self.state / "probe-token").unlink()
        self.assertNotIn("probe-token", self.call("/api/bridge/pairing", {})[1])

    def test_the_route_takes_an_empty_json_object_from_a_local_page(self):
        self.assertEqual(self.call("/api/bridge/pairing", {"x": 1})[0], 400)
        self.assertEqual(self.call("/api/bridge/pairing", data=b"[]")[0], 400)
        self.assertEqual(self.call("/api/bridge/pairing", data=b"{")[0], 400)
        self.assertEqual(self.call("/api/bridge/pairing", {}, content_type="text/plain")[0], 415)
        self.assertEqual(self.call("/api/bridge/pairing", {}, origin="http://evil.test")[0], 403)
        self.assertEqual(self.call("/api/bridge", origin="http://evil.test")[0], 403)
        self.assertEqual(self.call("/api/bridge/other", {})[0], 405)
        self.assertEqual([call for call in self.gateway.calls if call[0] == "POST"], [])

    def test_a_status_without_a_name_does_not_invent_one(self):
        self.gateway.name = None
        self.assertIsNone(self.ask("/api/bridge")[1]["name"])


if __name__ == "__main__":
    unittest.main()
