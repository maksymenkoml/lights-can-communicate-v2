"""Recorded Hue client exchanges still get the same answers (pinned diyHue image only).

Each fixture in ``tests/golden/hue`` is one flow: its requests, the normalized
responses and the bridge state they lead to (see ``bridge/hue_parity.py``). A flow
runs in a fresh bootstrap; a difference fails with the flow and the first differing
field. ``HUE_PARITY_UPDATE=1`` with a writable checkout rewrites the expected side
from the current runtime, for a new flow or a deliberate change.
"""

import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests/golden/hue"
REPLAY = ROOT / "tests/hue_parity_replay.py"


def first_difference(expected, actual, path="$"):
    """The path and both values of the first difference, or None."""
    if type(expected) is not type(actual):
        return path, expected, actual
    if isinstance(expected, dict):
        for key in sorted(set(expected) | set(actual)):
            if key not in expected or key not in actual:
                return f"{path}.{key}", expected.get(key, "<absent>"), actual.get(key, "<absent>")
            found = first_difference(expected[key], actual[key], f"{path}.{key}")
            if found:
                return found
        return None
    if isinstance(expected, list):
        for index, (left, right) in enumerate(zip(expected, actual)):
            found = first_difference(left, right, f"{path}[{index}]")
            if found:
                return found
        if len(expected) != len(actual):
            return f"{path}.length", len(expected), len(actual)
        return None
    return None if expected == actual else (path, expected, actual)


# A ``files`` value that makes the name a folder, so a write to it fails.
FOLDER = object()


def replay(fixture, capture=None, enforce=None, files=None):
    """The normalized result of a flow.

    ``files`` maps a state file name to the JSON it holds before the gateway starts,
    or to FOLDER.

    With ``capture`` True or False the gateway runs with that capture setting, and the
    result comes with the capture file (None when absent), the bridge's keys, tokens
    and id at the end of the flow, and the file mode. With ``enforce`` True or False
    the gateway runs with that refusal setting, and the result comes with the request
    log.
    """
    with tempfile.TemporaryDirectory(prefix="tmp_parity-") as directory:
        state = Path(directory) / "state"
        state.mkdir()
        for name, data in (files or {}).items():
            if data is FOLDER:
                (state / name).mkdir()
            else:
                (state / name).parent.mkdir(parents=True, exist_ok=True)
                (state / name).write_text(json.dumps(data))
        result = Path(directory) / "result.json"
        process = subprocess.run(
            [sys.executable, "-B", str(REPLAY), str(state), str(ROOT / "bridge/bootstrap.py"),
             str(fixture), str(result)],
            capture_output=True, text=True, timeout=120, cwd=state,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1",
                 "PROBE_HUE_CAPTURE": "true" if capture else "false",
                 "PROBE_HUE_ENFORCE": "true" if enforce else "false"})
        if process.returncode != 0:
            raise AssertionError(f"{fixture.name}: replay failed\n{process.stderr[-2500:]}")
        if enforce is not None:
            log = [json.loads(line) for line in
                   (state / "requests.jsonl").read_text().splitlines()]
            return json.loads(result.read_text()), log
        if capture is None:
            return json.loads(result.read_text())
        path = state / "hue-capture.jsonl"
        recorded = path.read_text() if path.exists() else None
        secrets = json.loads(Path(f"{result}.secrets").read_text())
        mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else None
        return json.loads(result.read_text()), recorded, secrets, mode


class FixtureFormatTests(unittest.TestCase):
    def test_every_fixture_is_a_complete_flow(self):
        fixtures = sorted(GOLDEN.glob("*.json"))
        self.assertTrue(fixtures)
        for fixture in fixtures:
            with self.subTest(fixture=fixture.name):
                data = json.loads(fixture.read_text())
                self.assertEqual(data["flow"], fixture.stem)
                self.assertIn(data["source"], ("synthetic", "capture"))
                self.assertIn("state", data)
                self.assertLessEqual(set(data.get("keys", {}).values()), {"probe", "invalid"})
                for step in data["steps"]:
                    self.assertTrue("mark" in step or {"request", "response"} <= set(step))

    def test_fixtures_hold_no_keys_or_lan_details(self):
        sys.path.insert(0, str(ROOT / "bridge"))
        import hue_parity
        for fixture in sorted(GOLDEN.glob("*.json")):
            text = fixture.read_text()
            with self.subTest(fixture=fixture.name):
                for pattern in (hue_parity._KEY, hue_parity._IP, hue_parity._MAC):
                    self.assertIsNone(pattern.search(text), pattern.pattern)
                # Home coordinates stay out.
                self.assertIsNone(re.search(r'"(lat|long|latitude|longitude)": (?!"<location>")',
                                            text))
                self.assertNotIn("001788FFFE", text.upper())


@unittest.skipUnless(Path("/opt/hue-emulator/HueEmulator3.py").exists(),
                     "Requires the pinned public diyHue image")
class ParityReplayTests(unittest.TestCase):
    def test_recorded_flows_get_the_same_answers(self):
        update = os.environ.get("HUE_PARITY_UPDATE") == "1"
        for fixture in sorted(GOLDEN.glob("*.json")):
            with self.subTest(flow=fixture.stem):
                data = json.loads(fixture.read_text())
                result = replay(fixture)
                if update:
                    data["steps"] = result["steps"]
                    data["state"] = result["state"]
                    fixture.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
                    continue
                expected = {"steps": data["steps"], "state": data["state"]}
                found = first_difference(expected, result)
                if found:
                    where, wanted, got = found
                    self.fail(f"{fixture.stem}: {where}: expected {json.dumps(wanted)[:300]}, "
                              f"got {json.dumps(got)[:300]}")


@unittest.skipUnless(Path("/opt/hue-emulator/HueEmulator3.py").exists(),
                     "Requires the pinned public diyHue image")
class CaptureTests(unittest.TestCase):
    def test_a_key_the_bridge_does_not_know_is_not_captured(self):
        foreign = "Zq7xR2mWb9TnK4pLs8vYc3HdF6gJ1aE5uQ0oIiXy"
        with tempfile.TemporaryDirectory(prefix="tmp_parity-") as directory:
            fixture = Path(directory) / "foreign-key.json"
            fixture.write_text(json.dumps({"flow": "foreign-key", "source": "synthetic", "steps": [
                {"request": {"method": "GET", "path": f"/api/{foreign}/lights"}},
                {"request": {"method": "GET", "path": "/clip/v2/resource/light",
                             "headers": {"hue-application-key": foreign}}},
                # Outside the pairing window: the bridge never adds this client.
                {"request": {"method": "POST", "path": "/api/",
                             "body": {"devicetype": "Hue#Stranger's iPad"}}}]}))
            result, recorded, _, _ = replay(fixture, capture=True)
        self.assertEqual([step["response"]["status"] for step in result["steps"]],
                         [200, 403, 200])
        self.assertIn("link button not pressed", json.dumps(result["steps"][2]))
        self.assertNotIn(foreign, recorded)
        self.assertNotIn("Stranger", recorded)
        exchanges = [json.loads(line) for line in recorded.splitlines()][2:-1]
        self.assertEqual(exchanges[0]["request"]["path"], "/api/<key:unknown>/lights")
        self.assertEqual(exchanges[1]["request"]["headers"]["hue-application-key"],
                         "<key:unknown>")
        self.assertEqual(exchanges[2]["request"]["body"], {"devicetype": "<client>"})

    def test_a_paired_client_and_a_bound_key_replay_together(self):
        # The pairing answer takes the free numbers below the bound key.
        with tempfile.TemporaryDirectory(prefix="tmp_parity-") as directory:
            fixture = Path(directory) / "pair-and-bound.json"
            fixture.write_text(json.dumps({
                "flow": "pair-and-bound", "source": "synthetic",
                "keys": {"<key:3>": "probe", "<key:4>": "invalid"}, "steps": [
                    {"request": {"method": "POST", "path": "/probe/link",
                                 "headers": {"X-Probe-Token": "<probe-token>"}}},
                    {"request": {"method": "POST", "path": "/api/",
                                 "body": {"devicetype": "<client>",
                                          "generateclientkey": True}}},
                    {"request": {"method": "GET", "path": "/api/<key:1>/config"}},
                    {"request": {"method": "GET", "path": "/clip/v2/resource/light",
                                 "headers": {"hue-application-key": "<key:3>"}}},
                    {"request": {"method": "GET", "path": "/clip/v2/resource/light",
                                 "headers": {"hue-application-key": "<key:4>"}}}]}))
            result = replay(fixture)
        steps = [step for step in result["steps"] if "response" in step]
        self.assertEqual([step["response"]["status"] for step in steps],
                         [200, 200, 200, 200, 403])
        self.assertEqual(steps[1]["response"]["body"][0]["success"],
                         {"clientkey": "<key:2>", "username": "<key:1>"})
        self.assertIn("whitelist", steps[2]["response"]["body"])

    def test_an_exchange_over_the_limit_is_not_captured(self):
        with tempfile.TemporaryDirectory(prefix="tmp_parity-") as directory:
            fixture = Path(directory) / "large-body.json"
            fixture.write_text(json.dumps({"flow": "large-body", "source": "synthetic", "steps": [
                {"request": {"method": "POST", "path": "/api/",
                             "body": {"devicetype": "x", "pad": "y" * (1024 * 1024)}}},
                {"request": {"method": "POST", "path": "/api/",
                             "body": {"devicetype": "x"}}}]}))
            _, recorded, _, _ = replay(fixture, capture=True)
        exchanges = [json.loads(line) for line in recorded.splitlines()][2:-1]
        self.assertEqual([e["request"].get("body") for e in exchanges],
                         [{"devicetype": "<client>"}])

    def test_a_chunked_request_is_not_captured_whatever_its_length_says(self):
        with tempfile.TemporaryDirectory(prefix="tmp_parity-") as directory:
            fixture = Path(directory) / "chunked.json"
            fixture.write_text(json.dumps({"flow": "chunked", "source": "synthetic", "steps": [
                {"request": {"method": "POST", "path": "/api/",
                             "headers": {"Transfer-Encoding": "gzip, Chunked"},
                             "body": {"devicetype": "chunked"}}},
                {"request": {"method": "POST", "path": "/api/",
                             "body": {"devicetype": "plain"}}}]}))
            _, recorded, _, _ = replay(fixture, capture=True)
        exchanges = [json.loads(line) for line in recorded.splitlines()][2:-1]
        self.assertEqual([e["request"]["body"] for e in exchanges], [{"devicetype": "<client>"}])
        # The request above carried both a chunked token and a Content-Length. The
        # pinned Werkzeug never exposes that length for a chunked body, so the hook
        # cannot trust it; this pins the runtime property the hook's check relies on.
        from werkzeug.test import EnvironBuilder
        from werkzeug.wrappers import Request
        environ = EnvironBuilder(method="POST", path="/api/", data=b'{"devicetype": "chunked"}',
                                 headers={"Transfer-Encoding": "gzip, Chunked"}).get_environ()
        self.assertEqual(environ["CONTENT_LENGTH"], "25")
        self.assertIsNone(Request(environ).content_length)

    def test_a_rejected_key_equal_to_a_route_segment_keeps_the_route(self):
        segment = "entertainment_configuration"
        with tempfile.TemporaryDirectory(prefix="tmp_parity-") as directory:
            fixture = Path(directory) / "route-key.json"
            fixture.write_text(json.dumps({"flow": "route-key", "source": "synthetic", "steps": [
                {"request": {"method": "GET", "path": f"/clip/v2/resource/{segment}",
                             "headers": {"hue-application-key": segment}}}]}))
            _, recorded, _, _ = replay(fixture, capture=True)
        exchange = [json.loads(line) for line in recorded.splitlines()][2]
        self.assertEqual(exchange["request"]["path"], f"/clip/v2/resource/{segment}")
        self.assertEqual(exchange["request"]["headers"]["hue-application-key"], "<key:unknown>")

    def test_a_rejected_key_repeated_in_the_body_is_masked_there_too(self):
        foreign = "Zq7xR2mWb9TnK4pLs8vYc3HdF6gJ1aE5uQ0oIiXy"
        with tempfile.TemporaryDirectory(prefix="tmp_parity-") as directory:
            fixture = Path(directory) / "body-key.json"
            fixture.write_text(json.dumps({"flow": "body-key", "source": "synthetic", "steps": [
                {"request": {"method": "POST", "path": "/api/",
                             "headers": {"hue-application-key": foreign},
                             "body": {"devicetype": "x", "username": foreign}}}]}))
            _, recorded, _, _ = replay(fixture, capture=True)
        self.assertNotIn(foreign, recorded)
        exchange = [json.loads(line) for line in recorded.splitlines()][2]
        self.assertEqual(exchange["request"]["body"]["username"], "<key:unknown>")
        self.assertEqual(exchange["request"]["path"], "/api/")

    def test_nothing_is_captured_without_the_setting(self):
        _, recorded, _, _ = replay(GOLDEN / "gallery-scene.json", capture=False)
        self.assertIsNone(recorded)

    def test_a_captured_session_holds_the_exchanges_without_secrets(self):
        sys.path.insert(0, str(ROOT / "bridge"))
        from hue_parity import renumbered
        for flow in ("pairing", "gallery-scene"):
            with self.subTest(flow=flow):
                result, recorded, secrets, mode = replay(GOLDEN / f"{flow}.json", capture=True)
                self.assertIsNotNone(recorded)
                self.assertEqual(mode, 0o600)
                lines = [json.loads(line) for line in recorded.splitlines()]
                self.assertEqual(lines[0]["kind"], "seed")
                self.assertTrue(any(item["type"] == "light" for item in lines[0]["state"]))
                exchanges = [line for line in lines if line["kind"] == "exchange"]
                # The replay reads the resources before the flow and after it.
                self.assertEqual({e["request"]["path"] for e in exchanges[::len(exchanges) - 1]},
                                 {"/clip/v2/resource"})
                exchanges = exchanges[1:-1]
                # Each client request after the seed, in order; the probe link is the
                # bridge's own button and is not a client exchange.
                expected = [step for step in result["steps"] if "request" in step
                            and not step["request"]["path"].startswith("/probe/")]
                captured = renumbered([[e["request"]["method"], e["request"]["path"],
                                        e["response"]] for e in exchanges])
                replayed = renumbered([[s["request"]["method"], s["request"]["path"],
                                        s["response"]] for s in expected])
                self.assertEqual(captured, replayed)
                self.assertGreaterEqual(len(secrets), 3)  # token, bridge id, probe key
                for secret in secrets:
                    self.assertNotIn(secret.lower(), recorded.lower())
                self.assertNotIn("127.0.0.1", recorded)



@unittest.skipUnless(Path("/opt/hue-emulator/HueEmulator3.py").exists(),
                     "Requires the pinned public diyHue image")
class RefusalTests(unittest.TestCase):
    LIGHT = "/clip/v2/resource/light/<light:/lights/1>"
    # diyHue deletes a light that a running Entertainment area still lists, then
    # cannot list its resources; a missing scene shows the refusal without that.
    SCENE = "/clip/v2/resource/scene/00000000-0000-4000-8000-000000000000"

    def flow(self, enforce):
        app = {"hue-application-key": "<key:1>"}
        with tempfile.TemporaryDirectory(prefix="tmp_parity-") as directory:
            fixture = Path(directory) / "unsupported-writes.json"
            fixture.write_text(json.dumps({
                "flow": "unsupported-writes", "source": "synthetic",
                "keys": {"<key:3>": "probe"}, "steps": [
                    {"request": {"method": "POST", "path": "/probe/link",
                                 "headers": {"X-Probe-Token": "<probe-token>"}}},
                    {"request": {"method": "POST", "path": "/api/",
                                 "body": {"devicetype": "<client>"}}},
                    {"request": {"method": "PUT", "path": self.LIGHT, "headers": app,
                                 "body": {"on": {"on": True}}}},
                    {"request": {"method": "PUT", "path": "/api/<key:1>/lights/1/state",
                                 "body": {"on": False}}},
                    {"request": {"method": "GET", "path": self.LIGHT, "headers": app}},
                    {"request": {"method": "DELETE", "path": self.SCENE, "headers": app}},
                    # The bridge's own user is project traffic, never refused.
                    {"request": {"method": "PUT", "path": "/api/<key:3>/lights/2/state",
                                 "body": {"on": False}}},
                    {"request": {"method": "PATCH", "path": "/api/<key:1>/lights/1/state",
                                 "body": {"on": False}}}]}))
            result, log = replay(fixture, enforce=enforce)
        steps = [step["response"] for step in result["steps"]]
        return steps, [event for event in log if event["path"] != "/clip/v2/resource"]

    def test_with_enforcement_unsupported_writes_are_refused_and_change_nothing(self):
        steps, log = self.flow(enforce=True)
        self.assertEqual(steps[3]["body"][0]["error"]["type"], 4)
        self.assertEqual(steps[3]["body"][0]["error"]["address"], "/lights/1/state")
        self.assertTrue(steps[4]["body"]["data"][0]["on"]["on"])
        self.assertEqual(steps[5]["status"], 405)
        # The replay records the unknown id in the answer as a new one.
        self.assertEqual(steps[5]["body"]["errors"][0]["description"],
                         "method, DELETE, not available for resource, "
                         "/clip/v2/resource/scene/<new:1>")
        self.assertIn("success", json.dumps(steps[6]["body"]))
        # A write that no route serves on a Hue path is refused in the Hue format too.
        self.assertEqual(steps[7]["status"], 200)
        self.assertEqual(steps[7]["body"][0]["error"]["type"], 4)
        refused = [(event["method"], event["path"]) for event in log if event.get("refused")]
        self.assertEqual(refused, [("PUT", "/api/<key>/lights/1/state"), ("DELETE", self.SCENE),
                                   ("PATCH", "/api/<key>/lights/1/state")])

    def test_without_enforcement_unsupported_requests_are_only_logged(self):
        steps, log = self.flow(enforce=False)
        self.assertIn("success", json.dumps(steps[3]["body"]))
        self.assertFalse(steps[4]["body"]["data"][0]["on"]["on"])
        self.assertFalse(any(event.get("refused") for event in log))
        unsupported = [(event["method"], event["path"].split("/")[1])
                       for event in log if event.get("unsupported")]
        self.assertIn(("PUT", "api"), unsupported)
        self.assertIn(("DELETE", "clip"), unsupported)
        self.assertNotEqual(steps[5]["status"], 405)
        supported = [event for event in log if event["method"] == "POST"
                     and event["path"] == "/api/"]
        self.assertTrue(supported)
        self.assertNotIn("unsupported", supported[0])
        # A method no route serves keeps Flask's answer when only observed.
        self.assertEqual(steps[7]["status"], 404)


@unittest.skipUnless(Path("/opt/hue-emulator/HueEmulator3.py").exists(),
                     "Requires the pinned public diyHue image")
class ResourceIntegrityTests(unittest.TestCase):
    """The resources a Hue bridge lists hold together as on a real bridge."""

    KEY = {"hue-application-key": "<key:1>"}

    def flow(self, name, steps, files=None):
        with tempfile.TemporaryDirectory(prefix="tmp_parity-") as directory:
            fixture = Path(directory) / f"{name}.json"
            fixture.write_text(json.dumps({"flow": name, "source": "synthetic",
                                           "keys": {"<key:1>": "probe", "<key:9>": "invalid"},
                                           "steps": steps}))
            return [step["response"] for step in replay(fixture, files=files)["steps"]
                    if "response" in step]

    def listing(self):
        answer = self.flow("listing", [{"request": {
            "method": "GET", "path": "/clip/v2/resource", "headers": self.KEY}}])[0]
        return answer["body"]["data"]

    def test_each_listed_resource_is_found_by_its_id(self):
        # The Hue app reads a resource it found in the listing by its id; the
        # bridge's own resources (its device, services and home) were not found.
        listed = [item for item in self.listing()
                  if re.fullmatch(r"<[a-z_]+[:@>].*", item["id"])]
        self.assertIn("<device:bridge>", [item["id"] for item in listed])
        answers = self.flow("by-id", [{"request": {
            "method": "GET", "path": f"/clip/v2/resource/{item['type']}/{item['id']}",
            "headers": self.KEY}} for item in listed])
        for item, answer in zip(listed, answers):
            with self.subTest(resource=item["id"]):
                self.assertEqual(answer["status"], 200)
                self.assertEqual(answer["body"], {"errors": [], "data": [item]})

    def test_a_gradient_light_reports_its_mounting_and_pixels(self):
        # A real bridge reports how a gradient light is mounted; the Hue app does
        # not place a gradient light whose mounting is not set.
        gradients = [item for item in self.listing()
                     if item["type"] == "light" and "gradient" in item]
        self.assertTrue(gradients)
        for light in gradients:
            with self.subTest(light=light["id"]):
                gradient = light["gradient"]
                self.assertIn(gradient["mode"], gradient["mode_values"])
                self.assertIsInstance(gradient["pixel_count"], int)
                self.assertGreaterEqual(gradient["pixel_count"], gradient["points_capable"])
                mounting = light["content_configuration"]
                self.assertEqual(mounting["order"]["status"], "set")
                self.assertEqual(mounting["orientation"]["status"], "set")
                self.assertIn(mounting["association"]["association"],
                              ("screen", "not_associated"))

    def test_the_area_places_a_gradient_light_by_its_start_and_end(self):
        # As the Hue app places lights (owner session, 2026-12-01): a gradient light
        # by two positions, any other at one. With more, the app reports the
        # gradient lights as not set up.
        listing = self.listing()
        gradients = {item["id"].replace("<light:", "<entertainment:")
                     for item in listing if item["type"] == "light" and "gradient" in item}
        area = next(item for item in listing if item["type"] == "entertainment_configuration")
        for location in area["locations"]["service_locations"]:
            rid = location["service"]["rid"]
            with self.subTest(service=rid):
                self.assertEqual(len(location["positions"]), 2 if rid in gradients else 1)
                self.assertEqual(location["position"], location["positions"][0])

    def test_the_area_keeps_the_placement_the_hue_app_sets(self):
        area = ("/clip/v2/resource/entertainment_configuration/"
                "<entertainment_configuration:/groups/90>")
        start, end = {"x": -0.64, "y": 0.55, "z": -0.77}, {"x": -0.64, "y": 0.55, "z": 0.77}
        placement = {"locations": {"service_locations": [{
            "equalization_factor": 1.0, "positions": [start, end],
            "service": {"rid": "<entertainment:/lights/1>", "rtype": "entertainment"}}]}}
        wrong = {"locations": {"service_locations": [{
            "positions": [start, end, start],
            "service": {"rid": "<entertainment:/lights/1>", "rtype": "entertainment"}}]}}
        get = {"request": {"method": "GET", "path": area, "headers": self.KEY}}
        before, kept, refused, after = self.flow("placement", [
            get,
            {"request": {"method": "PUT", "path": area, "headers": self.KEY, "body": placement}},
            {"request": {"method": "PUT", "path": area, "headers": self.KEY, "body": wrong}},
            get])
        self.assertEqual(kept["status"], 200)
        self.assertEqual(refused["status"], 400)
        self.assertEqual(after["status"], 200)
        shown = after["body"]["data"][0]
        location = next(row for row in shown["locations"]["service_locations"]
                        if row["service"]["rid"] == "<entertainment:/lights/1>")
        self.assertEqual(location["positions"], [start, end])
        # The stream keeps its channels and their positions.
        self.assertEqual(shown["channels"], before["body"]["data"][0]["channels"])

    def test_the_hue_app_and_light_studio_share_the_placement(self):
        sys.path.insert(0, str(ROOT / "bridge"))
        from desk_layout import validate_layout
        from hue_placement import shown, to_hue
        from test_desk_layout import version_seven

        files = {"desk-layout.json": version_seven()}
        area = ("/clip/v2/resource/entertainment_configuration/"
                "<entertainment_configuration:/groups/90>")
        get = {"request": {"method": "GET", "path": area, "headers": self.KEY}}
        migrated = validate_layout(version_seven())
        rows = {row["id"]: row for row in migrated["devices"]}
        screen = migrated["screen"]
        before = self.flow("studio-placement", [get], files)[0]["body"]["data"][0]
        locations = {row["service"]["rid"]: row["positions"]
                     for row in before["locations"]["service_locations"]}
        # The app shows where Light Studio places a light.
        self.assertEqual(locations["<entertainment:/lights/4>"],
                         shown(rows["play-left"], screen, gradient=False, zones=1))
        # The app sends every light; only play-left moved: 30 cm right, 15 cm up and
        # 15 cm further from the front wall.
        sent = {rid: [dict(p) for p in positions] for rid, positions in locations.items()}
        for position in sent["<entertainment:/lights/4>"]:
            position.update(x=position["x"] + 0.1, y=position["y"] - 0.1,
                            z=position["z"] + 0.1)
        body = {"locations": {"service_locations": [
            {"equalization_factor": 1.0, "positions": positions,
             "service": {"rid": rid, "rtype": "entertainment"}}
            for rid, positions in sent.items()]}}
        put = {"request": {"method": "PUT", "path": area, "headers": self.KEY, "body": body}}
        kept, after = self.flow("studio-move", [put, get], files)
        self.assertEqual(kept["status"], 200)
        shown_after = {row["service"]["rid"]: row["positions"]
                       for row in after["body"]["data"][0]["locations"]["service_locations"]}
        moved = rows["play-left"]["positionCm"]
        self.assertEqual(shown_after["<entertainment:/lights/4>"],
                         [to_hue(moved["x"] + 30, moved["height"] + 15, moved["depth"] + 15)])
        for rid in set(locations) - {"<entertainment:/lights/4>"}:
            with self.subTest(service=rid):
                self.assertEqual(shown_after[rid], locations[rid])

    AREA = "/clip/v2/resource/entertainment_configuration/<entertainment_configuration:/groups/90>"

    def placement_body(self, locations):
        return {"locations": {"service_locations": [
            {"equalization_factor": 1.0, "positions": positions,
             "service": {"rid": rid, "rtype": "entertainment"}}
            for rid, positions in locations.items()]}}

    def shown_locations(self, answer):
        return {row["service"]["rid"]: row["positions"]
                for row in answer["body"]["data"][0]["locations"]["service_locations"]}

    def test_a_stale_echo_does_not_undo_a_light_studio_move(self):
        # The app read the area, Light Studio then moved play-left, and the app sends
        # a move of play-right with play-left where it read it.
        sys.path.insert(0, str(ROOT / "bridge"))
        from desk_layout import validate_layout
        from hue_placement import to_hue
        from test_desk_layout import version_seven

        files = {"desk-layout.json": version_seven()}
        rows = {row["id"]: row for row in validate_layout(version_seven())["devices"]}
        get = {"request": {"method": "GET", "path": self.AREA, "headers": self.KEY}}
        read = self.shown_locations(self.flow("studio-read", [get], files)[0])
        left, right = rows["play-left"]["positionCm"], rows["play-right"]["positionCm"]
        studio = {"x": left["x"] - 20, "height": left["height"] + 10,
                  "depth": left["depth"] + 25}
        sent = {rid: [dict(p) for p in positions] for rid, positions in read.items()}
        # play-right: 30 cm right and 15 cm further from the front wall.
        for position in sent["<entertainment:/lights/6>"]:
            position.update(x=position["x"] + 0.1, y=position["y"] - 0.1)
        put = {"request": {"method": "PUT", "path": self.AREA, "headers": self.KEY,
                           "body": self.placement_body(sent)}}
        _, kept, after = self.flow("studio-stale-echo", [
            get, {"studio": {"play-left": studio}}, put, get], files)
        self.assertEqual(kept["status"], 200)
        shown = self.shown_locations(after)
        self.assertEqual(shown["<entertainment:/lights/4>"],
                         [to_hue(studio["x"], studio["height"], studio["depth"])])
        self.assertEqual(shown["<entertainment:/lights/6>"],
                         [to_hue(right["x"] + 30, right["height"], right["depth"] + 15)])

    def test_a_failed_lookup_does_not_reset_what_the_app_knows(self):
        # The app read the area, Light Studio moved play-left, the app looked up an
        # area that does not exist (the bridge answers from its typed listing, which
        # serializes the desk area without returning it), and the app then sends a move
        # of play-right with play-left where it read it: Studio's move stays.
        sys.path.insert(0, str(ROOT / "bridge"))
        from desk_layout import validate_layout
        from hue_placement import to_hue
        from test_desk_layout import version_seven

        files = {"desk-layout.json": version_seven()}
        rows = {row["id"]: row for row in validate_layout(version_seven())["devices"]}
        get = {"request": {"method": "GET", "path": self.AREA, "headers": self.KEY}}
        missing = {"request": {"method": "GET", "headers": self.KEY, "path": (
            "/clip/v2/resource/entertainment_configuration/"
            "00000000-0000-4000-8000-000000000000")}}
        read = self.shown_locations(self.flow("lookup-read", [get], files)[0])
        left = rows["play-left"]["positionCm"]
        studio = {**left, "x": left["x"] - 20}
        sent = {rid: [dict(p) for p in positions] for rid, positions in read.items()}
        for position in sent["<entertainment:/lights/6>"]:
            position.update(x=position["x"] + 0.1)
        put = {"request": {"method": "PUT", "path": self.AREA, "headers": self.KEY,
                           "body": self.placement_body(sent)}}
        _, lookup, kept, after = self.flow("lookup-failed", [
            get, {"studio": {"play-left": studio}}, missing, put, get], files)
        self.assertNotIn("<entertainment:/lights/4>", json.dumps(lookup["body"]))
        self.assertEqual(kept["status"], 200)
        self.assertEqual(self.shown_locations(after)["<entertainment:/lights/4>"],
                         [to_hue(studio["x"], studio["height"], studio["depth"])])

    def test_the_monitor_strip_in_a_room_without_a_screen_moves_with_the_app(self):
        # A room without a screen keeps the strip at its own place, and the app shows
        # it there: a move in the app is a move of its row.
        sys.path.insert(0, str(ROOT / "bridge"))
        from desk_layout import validate_layout
        from rooms import FIRST_ROOM, ROOMS_VERSION
        from test_desk_layout import version_seven

        layout = validate_layout(version_seven())
        layout.pop("screen")
        layout.pop("seat")
        files = {"rooms.json": {"version": ROOMS_VERSION, "rooms": [FIRST_ROOM],
                                "lights": {}, "sync": None, "default": FIRST_ROOM},
                 f"rooms/{FIRST_ROOM}.json": layout}
        get = {"request": {"method": "GET", "path": self.AREA, "headers": self.KEY}}
        strip = "<entertainment:/lights/3>"
        read = self.shown_locations(self.flow("strip-read", [get], files)[0])
        sent = {rid: [dict(p) for p in positions] for rid, positions in read.items()}
        for position in sent[strip]:
            position.update(x=position["x"] + 0.1)
        put = {"request": {"method": "PUT", "path": self.AREA, "headers": self.KEY,
                           "body": self.placement_body(sent)}}
        kept, after = self.flow("strip-moves", [get, put, get], files)[1:]
        self.assertEqual(kept["status"], 200)
        for old, new in zip(read[strip], self.shown_locations(after)[strip]):
            self.assertAlmostEqual(new["x"], old["x"] + 0.1, places=5)

    def test_a_partial_update_keeps_the_pending_movement_of_another_light(self):
        # The app moves play-left 2 cm (below the grid step: nothing saved), then
        # sends only play-right, which saves the room, then moves play-left 2 cm more:
        # the 4 cm in all make one step.
        sys.path.insert(0, str(ROOT / "bridge"))
        from desk_layout import validate_layout
        from hue_placement import to_hue
        from test_desk_layout import version_seven

        files = {"desk-layout.json": version_seven()}
        rows = {row["id"]: row for row in validate_layout(version_seven())["devices"]}
        get = {"request": {"method": "GET", "path": self.AREA, "headers": self.KEY}}
        read = self.shown_locations(self.flow("partial-read", [get], files)[0])
        left_id, right_id = "<entertainment:/lights/4>", "<entertainment:/lights/6>"

        def put(shifts):
            sent = {rid: [dict(p, x=p["x"] + dx) for p in read[rid]]
                    for rid, dx in shifts.items()}
            return {"request": {"method": "PUT", "path": self.AREA, "headers": self.KEY,
                                "body": self.placement_body(sent)}}

        steps = self.flow("partial-moves", [
            get, put({left_id: 2 / 300}), put({right_id: 30 / 300}),
            put({left_id: 4 / 300}), get], files)
        self.assertEqual([step["status"] for step in steps[1:4]], [200, 200, 200])
        left = rows["play-left"]["positionCm"]
        self.assertEqual(self.shown_locations(steps[4])[left_id],
                         [to_hue(left["x"] + 5, left["height"], left["depth"])])

    def test_a_read_that_overlaps_an_update_does_not_make_a_retry_move_twice(self):
        # The app reads the area again while it sends a move: the bridge serializes
        # the area before the move is saved and finishes the read after it. That read
        # must not put the old positions back as what the app knows, or the same update
        # sent again (a retry) would move the light a second time.
        sys.path.insert(0, str(ROOT / "bridge"))
        from desk_layout import validate_layout
        from hue_placement import to_hue
        from test_desk_layout import version_seven

        files = {"desk-layout.json": version_seven()}
        rows = {row["id"]: row for row in validate_layout(version_seven())["devices"]}
        get = {"request": {"method": "GET", "path": self.AREA, "headers": self.KEY}}
        read = self.shown_locations(self.flow("overlap-read", [get], files)[0])
        sent = {rid: [dict(p) for p in positions] for rid, positions in read.items()}
        for position in sent["<entertainment:/lights/4>"]:
            position.update(x=position["x"] + 0.1)
        put = {"request": {"method": "PUT", "path": self.AREA, "headers": self.KEY,
                           "body": self.placement_body(sent)}}
        steps = self.flow("overlap-moves", [get, {**get, "during": put}, put, get], files)
        self.assertEqual([step["status"] for step in steps[1:4]], [200, 200, 200])
        left = rows["play-left"]["positionCm"]
        self.assertEqual(self.shown_locations(steps[4])["<entertainment:/lights/4>"],
                         [to_hue(left["x"] + 30, left["height"], left["depth"])])

    def test_a_read_that_overlaps_an_update_shows_the_state_it_keeps(self):
        # The update lands after the area is serialized, or while its places are being
        # collected (the lock holds it back until they are). Either way the read is
        # answered with the state it keeps as what the app knows: the app that echoes
        # it for play-left while it moves play-right, or retries the update, moves
        # nothing back and nothing twice.
        sys.path.insert(0, str(ROOT / "bridge"))
        from desk_layout import validate_layout
        from hue_placement import to_hue
        from test_desk_layout import version_seven

        files = {"desk-layout.json": version_seven()}
        rows = {row["id"]: row for row in validate_layout(version_seven())["devices"]}
        get = {"request": {"method": "GET", "path": self.AREA, "headers": self.KEY}}
        read = self.shown_locations(self.flow("overlap-state-read", [get], files)[0])
        left_id, right_id = "<entertainment:/lights/4>", "<entertainment:/lights/6>"

        def put(moves):
            sent = {rid: [dict(p, x=p["x"] + moves.get(rid, 0)) for p in positions]
                    for rid, positions in read.items()}
            return {"request": {"method": "PUT", "path": self.AREA, "headers": self.KEY,
                                "body": self.placement_body(sent)}}

        left, right = rows["play-left"]["positionCm"], rows["play-right"]["positionCm"]
        for at in ("serialized", "positions"):
            with self.subTest(at=at):
                move = put({left_id: 0.1})
                echo = put({left_id: 0.1, right_id: 0.1})
                steps = self.flow(f"overlap-state-{at}", [
                    get, {**get, "during": {**move, "at": at}}, move, echo, get], files)
                self.assertEqual([step["status"] for step in steps[1:5]], [200] * 4)
                self.assertEqual(self.shown_locations(steps[2])[left_id],
                                 [to_hue(left["x"] + 30, left["height"], left["depth"])])
                final = self.shown_locations(steps[5])
                self.assertEqual(final[left_id],
                                 [to_hue(left["x"] + 30, left["height"], left["depth"])])
                self.assertEqual(final[right_id],
                                 [to_hue(right["x"] + 30, right["height"], right["depth"])])

    def test_a_retry_of_an_accepted_update_moves_nothing_whatever_reads_overlapped_it(self):
        # The app read play-left at its place; Light Studio moved it 30 cm on; the app
        # sends a move of 30 cm while a second read is in flight: the update adds them
        # (60 cm from the first place), so what is saved differs from what was sent.
        # The read that finishes after it shows the saved place and is what the app
        # knows, but the same update sent again is a retry and moves nothing.
        sys.path.insert(0, str(ROOT / "bridge"))
        from desk_layout import validate_layout
        from hue_placement import to_hue
        from test_desk_layout import version_seven

        files = {"desk-layout.json": version_seven()}
        rows = {row["id"]: row for row in validate_layout(version_seven())["devices"]}
        get = {"request": {"method": "GET", "path": self.AREA, "headers": self.KEY}}
        read = self.shown_locations(self.flow("retry-read", [get], files)[0])
        left = rows["play-left"]["positionCm"]
        studio = {**left, "x": left["x"] + 30}
        sent = {rid: [dict(p) for p in positions] for rid, positions in read.items()}
        for position in sent["<entertainment:/lights/4>"]:
            position.update(x=position["x"] + 0.1)
        put = {"request": {"method": "PUT", "path": self.AREA, "headers": self.KEY,
                           "body": self.placement_body(sent)}}
        for at in ("serialized", "positions"):
            with self.subTest(at=at):
                steps = self.flow(f"retry-{at}", [
                    get, {"studio": {"play-left": studio}},
                    {**get, "during": {**put, "at": at}}, put, put, get], files)
                self.assertEqual([step["status"] for step in steps[1:5]], [200] * 4)
                self.assertEqual(self.shown_locations(steps[5])["<entertainment:/lights/4>"],
                                 [to_hue(left["x"] + 60, left["height"], left["depth"])])

    def test_an_edit_that_repeats_a_light_of_the_last_update_is_not_a_retry(self):
        # As in the retry test the update saves play-left 60 cm on (30 from Light
        # Studio, 30 from the app), and the read that overlapped it shows that. The app
        # then moves play-left back to where it sent it and moves play-right in the
        # same update: not a retry, so both move.
        sys.path.insert(0, str(ROOT / "bridge"))
        from desk_layout import validate_layout
        from hue_placement import to_hue
        from test_desk_layout import version_seven

        files = {"desk-layout.json": version_seven()}
        rows = {row["id"]: row for row in validate_layout(version_seven())["devices"]}
        get = {"request": {"method": "GET", "path": self.AREA, "headers": self.KEY}}
        read = self.shown_locations(self.flow("edit-read", [get], files)[0])
        left, right = rows["play-left"]["positionCm"], rows["play-right"]["positionCm"]
        studio = {**left, "x": left["x"] + 30}

        def put(moves):
            sent = {rid: [dict(p, x=p["x"] + moves.get(rid, 0)) for p in positions]
                    for rid, positions in read.items()}
            return {"request": {"method": "PUT", "path": self.AREA, "headers": self.KEY,
                                "body": self.placement_body(sent)}}

        left_id, right_id = "<entertainment:/lights/4>", "<entertainment:/lights/6>"
        first, second = put({left_id: 0.1}), put({left_id: 0.1, right_id: 0.1})
        steps = self.flow("edit-moves", [
            get, {"studio": {"play-left": studio}}, {**get, "during": first}, second, get],
            files)
        self.assertEqual([step["status"] for step in steps[1:4]], [200, 200, 200])
        final = self.shown_locations(steps[4])
        self.assertEqual(final[left_id],
                         [to_hue(left["x"] + 30, left["height"], left["depth"])])
        self.assertEqual(final[right_id],
                         [to_hue(right["x"] + 30, right["height"], right["depth"])])

    def test_a_placement_that_cannot_be_saved_moves_no_light(self):
        sys.path.insert(0, str(ROOT / "bridge"))
        from test_desk_layout import version_seven

        # A folder where the placement file goes: the room saves, the placement not.
        files = {"desk-layout.json": version_seven(), "hue-placement.json": FOLDER}
        get = {"request": {"method": "GET", "path": self.AREA, "headers": self.KEY}}
        before = self.shown_locations(self.flow("studio-read", [get], files)[0])
        sent = {rid: [dict(p) for p in positions] for rid, positions in before.items()}
        # play-left moves across and in depth; neither stays.
        for position in sent["<entertainment:/lights/4>"]:
            position.update(x=position["x"] + 0.1, y=position["y"] - 0.1)
        put = {"request": {"method": "PUT", "path": self.AREA, "headers": self.KEY,
                           "body": self.placement_body(sent)}}
        failed, after = self.flow("studio-unsaved", [put, get], files)
        self.assertEqual(failed["status"], 503)
        self.assertEqual(self.shown_locations(after), before)

    def test_sub_grid_moves_without_a_read_add_up_to_a_step(self):
        # Two moves of 2.4 cm each, sent one after the other without a read: each is
        # below the 5 cm grid, together they are 4.8 cm and move the light one step.
        sys.path.insert(0, str(ROOT / "bridge"))
        from desk_layout import validate_layout
        from hue_placement import to_hue
        from test_desk_layout import version_seven

        files = {"desk-layout.json": version_seven()}
        rows = {row["id"]: row for row in validate_layout(version_seven())["devices"]}
        get = {"request": {"method": "GET", "path": self.AREA, "headers": self.KEY}}
        read = self.shown_locations(self.flow("subgrid-read", [get], files)[0])

        def put(shift):
            sent = {rid: [dict(p) for p in positions] for rid, positions in read.items()}
            for position in sent["<entertainment:/lights/4>"]:
                position.update(x=position["x"] + shift)
            return {"request": {"method": "PUT", "path": self.AREA, "headers": self.KEY,
                                "body": self.placement_body(sent)}}

        _, first, second, after = self.flow(
            "subgrid-moves", [get, put(0.008), put(0.016), get], files)
        self.assertEqual([first["status"], second["status"]], [200, 200])
        left = rows["play-left"]["positionCm"]
        self.assertEqual(self.shown_locations(after)["<entertainment:/lights/4>"],
                         [to_hue(left["x"] + 5, left["height"], left["depth"])])

    def test_the_remainder_of_a_partly_applied_move_carries_to_the_next_update(self):
        # The app moves a light 7 cm: the grid applies 5 and 2 are left over. It then
        # sends 2 cm more (9 cm from the read) without a read: the 4 cm since the last
        # applied step make the second step. Sending the last update again moves
        # nothing.
        sys.path.insert(0, str(ROOT / "bridge"))
        from desk_layout import validate_layout
        from hue_placement import to_hue
        from test_desk_layout import version_seven

        files = {"desk-layout.json": version_seven()}
        rows = {row["id"]: row for row in validate_layout(version_seven())["devices"]}
        get = {"request": {"method": "GET", "path": self.AREA, "headers": self.KEY}}
        read = self.shown_locations(self.flow("remainder-read", [get], files)[0])

        def put(centimeters):
            sent = {rid: [dict(p) for p in positions] for rid, positions in read.items()}
            for position in sent["<entertainment:/lights/4>"]:
                position.update(x=position["x"] + centimeters / 300)
            return {"request": {"method": "PUT", "path": self.AREA, "headers": self.KEY,
                                "body": self.placement_body(sent)}}

        steps = self.flow("remainder-moves", [get, put(7), put(9), put(9), get], files)
        self.assertEqual([step["status"] for step in steps[1:4]], [200, 200, 200])
        left = rows["play-left"]["positionCm"]
        self.assertEqual(self.shown_locations(steps[4])["<entertainment:/lights/4>"],
                         [to_hue(left["x"] + 10, left["height"], left["depth"])])

    def test_sub_grid_depth_moves_carry_their_remainder_like_the_left_right_axis(self):
        # Depth is Hue y: 150 cm is one unit, and the front wall is y = 1. Two moves of
        # 2.4 cm away from the front wall, sent without a read, are 4.8 cm together:
        # one step. Then a move of 7 cm applies 5 and leaves 2, which with 2 more cm
        # (9 cm from the read) make the second step; sending that again moves nothing.
        sys.path.insert(0, str(ROOT / "bridge"))
        from desk_layout import validate_layout
        from hue_placement import to_hue
        from test_desk_layout import version_seven

        files = {"desk-layout.json": version_seven()}
        rows = {row["id"]: row for row in validate_layout(version_seven())["devices"]}
        get = {"request": {"method": "GET", "path": self.AREA, "headers": self.KEY}}
        read = self.shown_locations(self.flow("depth-read", [get], files)[0])
        left = rows["play-left"]["positionCm"]

        def put(centimeters):
            sent = {rid: [dict(p) for p in positions] for rid, positions in read.items()}
            for position in sent["<entertainment:/lights/4>"]:
                position.update(y=position["y"] - centimeters / 150)
            return {"request": {"method": "PUT", "path": self.AREA, "headers": self.KEY,
                                "body": self.placement_body(sent)}}

        steps = self.flow("depth-sub-grid", [get, put(2.4), put(4.8), get], files)
        self.assertEqual([step["status"] for step in steps[1:3]], [200, 200])
        self.assertEqual(self.shown_locations(steps[3])["<entertainment:/lights/4>"],
                         [to_hue(left["x"], left["height"], left["depth"] + 5)])
        steps = self.flow("depth-remainder", [get, put(7), put(9), put(9), get], files)
        self.assertEqual([step["status"] for step in steps[1:4]], [200, 200, 200])
        self.assertEqual(self.shown_locations(steps[4])["<entertainment:/lights/4>"],
                         [to_hue(left["x"], left["height"], left["depth"] + 10)])

    def moves(self, name, files, shifts, studio=None):
        """Read the area, let Light Studio move play-left to ``studio``, send each
        ``(dx, dy, dz)`` of ``shifts`` (in Hue units, from the read, without a new read),
        read again: ``(rows, last read)``. A shift that is a dict is a Light Studio move
        of play-left to that place, between two updates."""
        sys.path.insert(0, str(ROOT / "bridge"))
        rows = {row["id"]: row for row in files["desk-layout.json"]["devices"]}
        get = {"request": {"method": "GET", "path": self.AREA, "headers": self.KEY}}
        read = self.shown_locations(self.flow(f"{name}-read", [get], files)[0])

        def put(dx, dy, dz):
            sent = {rid: [dict(p) for p in positions] for rid, positions in read.items()}
            for position in sent["<entertainment:/lights/4>"]:
                # The app keeps a position inside its area.
                position.update(**{axis: max(-1, min(1, position[axis] + shift))
                                   for axis, shift in (("x", dx), ("y", dy), ("z", dz))})
            return {"request": {"method": "PUT", "path": self.AREA, "headers": self.KEY,
                                "body": self.placement_body(sent)}}

        moved_in_studio = [{"studio": {"play-left": studio}}] if studio else []
        steps = self.flow(f"{name}-moves", [get] + moved_in_studio + [
            {"studio": {"play-left": shift}} if isinstance(shift, dict) else put(*shift)
            for shift in shifts] + [get], files)
        answers = [step["status"] for step in steps[1:-1] if "status" in step]
        self.assertEqual(answers, [200] * len([s for s in shifts if not isinstance(s, dict)]))
        return rows, steps[-1]["body"]["data"][0]["locations"]["service_locations"]

    def play_left(self, locations):
        from hue_placement import from_hue
        row = next(row for row in locations
                   if row["service"]["rid"] == "<entertainment:/lights/4>")
        return from_hue(row["positions"][0])

    # Where an axis is in a shift (dx, dy, dz) and in a place (x, height, depth).
    SHIFT_AXES = {"x": 0, "depth": 1, "height": 2}
    AXES = {"x": 0, "height": 1, "depth": 2}

    def test_the_same_update_again_never_moves_a_light(self):
        # 17.5 cm snaps the light 20 cm on; the identical update, sent again without a
        # read, leaves it there (it once snapped back 5 cm).
        from desk_layout import validate_layout
        from test_desk_layout import version_seven

        for name, shift in (("x", (17.5 / 300, 0, 0)), ("height", (0, 0, 17.5 / 150)),
                            ("depth", (0, -17.5 / 150, 0))):
            with self.subTest(axis=name):
                files = {"desk-layout.json": validate_layout(version_seven())}
                rows, once = self.moves(f"repeat-{name}", files, [shift])
                _, again = self.moves(f"repeat-{name}", files, [shift, shift])
                start = rows["play-left"]["positionCm"][name]
                for after in (once, again):
                    self.assertAlmostEqual(
                        self.play_left(after)[self.AXES[name]], start + 20, delta=0.01)

    def test_a_light_that_left_and_came_back_owes_the_app_no_remainder(self):
        # A 2 cm move leaves 2 cm of the grid step; Light Studio moves the light away
        # and back between two updates, then the app moves 2 cm more (4 from the
        # read). The light has been edited since, so only these 2 cm count: no step.
        from desk_layout import validate_layout
        from test_desk_layout import version_seven

        for name, span in (("x", 300), ("height", 150), ("depth", -150)):
            with self.subTest(axis=name):
                shifts = [[0, 0, 0], [0, 0, 0]]
                for shift, centimeters in zip(shifts, (2, 4)):
                    shift[self.SHIFT_AXES[name]] = centimeters / span
                files = {"desk-layout.json": validate_layout(version_seven())}
                start = next(row for row in files["desk-layout.json"]["devices"]
                             if row["id"] == "play-left")["positionCm"]
                away = {**start, name: start[name] + 50}
                _, after = self.moves(f"away-{name}", files,
                                      [shifts[0], away, dict(start), shifts[1]])
                self.assertAlmostEqual(self.play_left(after)[self.AXES[name]],
                                       start[name], delta=0.01)

    def test_a_move_the_wall_blocks_does_not_cancel_the_move_back(self):
        # The app read the light 10 cm from the wall; Light Studio moved it to 10 cm
        # from the wall on the other side of where it read. The app then asks for 30
        # cm on (the wall stops it) and, from the same read, for 5 cm back of that:
        # the light moves back at once.
        from desk_layout import validate_layout
        from test_desk_layout import version_seven

        for name, read, studio, limit, sign, span in (
                ("x", 350, 390, 400, 1, 300), ("height", 250, 290, 300, 1, 150),
                ("depth", 250, 290, 300, -1, 150)):
            with self.subTest(axis=name):
                files = {"desk-layout.json": validate_layout(version_seven())}
                row = next(row for row in files["desk-layout.json"]["devices"]
                           if row["id"] == "play-left")
                row["positionCm"][name] = read
                shifts = [[0, 0, 0], [0, 0, 0]]
                for shift, centimeters in zip(shifts, (30, 25)):
                    shift[self.SHIFT_AXES[name]] = sign * centimeters / span
                _, after = self.moves(f"wall-{name}", files, shifts,
                                      studio={**row["positionCm"], name: studio})
                self.assertAlmostEqual(
                    self.play_left(after)[self.AXES[name]], limit - 5, delta=0.01)

    def test_a_placement_whose_room_lock_cannot_be_taken_answers_503(self):
        sys.path.insert(0, str(ROOT / "bridge"))
        from rooms import EDIT_LOCK_FILE
        from test_desk_layout import version_seven

        # A folder where the lock file goes: the lock cannot be opened.
        files = {"desk-layout.json": version_seven(), EDIT_LOCK_FILE: FOLDER}
        get = {"request": {"method": "GET", "path": self.AREA, "headers": self.KEY}}
        before = self.shown_locations(self.flow("lock-read", [get], files)[0])
        sent = {rid: [dict(p) for p in positions] for rid, positions in before.items()}
        for position in sent["<entertainment:/lights/4>"]:
            position.update(x=position["x"] + 0.1)
        put = {"request": {"method": "PUT", "path": self.AREA, "headers": self.KEY,
                           "body": self.placement_body(sent)}}
        failed, after = self.flow("lock-unsaved", [put, get], files)
        self.assertEqual(failed["status"], 503)
        self.assertEqual(self.shown_locations(after), before)

    def test_a_placement_with_a_key_the_bridge_does_not_know_is_refused_alike(self):
        # The answer must not tell which lights the area holds.
        area = ("/clip/v2/resource/entertainment_configuration/"
                "<entertainment_configuration:/groups/90>")
        position = {"x": 0, "y": 0, "z": 0}
        answers = self.flow("placement-unknown-key", [
            {"request": {"method": "PUT", "path": area,
                         "headers": {"hue-application-key": "<key:9>"},
                         "body": {"locations": {"service_locations": [{
                             "positions": [position],
                             "service": {"rid": rid, "rtype": "entertainment"}}]}}}}
            for rid in ("<entertainment:/lights/4>", "00000000-0000-0000-0000-000000000000")])
        self.assertEqual([answer["status"] for answer in answers], [403, 403])
        self.assertEqual(answers[0]["body"], answers[1]["body"])

    def test_the_network_settings_read_as_on_a_hue_bridge_v2(self):
        # The Hue app reads them when it opens the bridge settings.
        config, wifi = self.flow("network-settings", [
            {"request": {"method": "GET", "path": "/api/<key:1>/config"}},
            {"request": {"method": "GET", "path": "/clip/v2/resource/wifi_connectivity",
                         "headers": self.KEY}}])
        for name, value in (("httpblocked", False), ("analyticsconsent", False),
                            ("starterkitid", ""), ("dhcp", True), ("proxyaddress", "none"),
                            ("proxyport", 0)):
            self.assertEqual(config["body"][name], value, name)
        for name in ("ipaddress", "netmask", "gateway"):
            self.assertRegex(config["body"][name], r"^\d+\.\d+\.\d+\.\d+$|^<", name)
        self.assertEqual(wifi["status"], 503)
        self.assertEqual(wifi["body"], {"errors": [{"description": "Service Unavailable"}]})


if __name__ == "__main__":
    unittest.main()
