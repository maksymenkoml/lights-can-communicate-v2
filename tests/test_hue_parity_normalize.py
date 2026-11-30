"""Hue client exchanges become comparable records without ids, keys or LAN details."""

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bridge"))

from hue_parity import Capture, Normalizer, renumbered, request_secrets, roles  # noqa: E402

LIGHT = "050b14cb-6e4f-55bf-910b-ecc92c6210bd"
DEVICE = "1c0c2f0e-0000-5000-8000-000000000003"
SERVICE = "2a2a2a2a-0000-5000-8000-000000000003"
BRIDGE_DEVICE = "3b3b3b3b-0000-5000-8000-000000000000"
ROOM = "d5e477f6-52cf-461a-8cff-fa76e56bfff5"
SCRIPT_A = "4c4c4c4c-0000-4000-8000-00000000000a"
SCRIPT_B = "4c4c4c4c-0000-4000-8000-00000000000b"
NEW_SCENE = "9e9e9e9e-1111-4111-8111-111111111111"

LISTING = [
    {"id": LIGHT, "id_v1": "/lights/3", "type": "light",
     "owner": {"rid": DEVICE, "rtype": "device"}},
    {"id": DEVICE, "id_v1": "/lights/3", "type": "device"},
    {"id": BRIDGE_DEVICE, "type": "device"},
    {"id": SERVICE, "type": "entertainment", "owner": {"rid": DEVICE, "rtype": "device"}},
    {"id": "6e6e6e6e-0000-5000-8000-000000000000", "type": "entertainment",
     "owner": {"rid": BRIDGE_DEVICE, "rtype": "device"}},
    {"id": ROOM, "id_v1": "/groups/1", "type": "room"},
    {"id": "5d5d5d5d-0000-4000-8000-000000000001", "type": "bridge",
     "owner": {"rid": BRIDGE_DEVICE, "rtype": "device"}},
    {"id": SCRIPT_A, "type": "behavior_script"},
    {"id": SCRIPT_B, "type": "behavior_script"},
]


class RoleTests(unittest.TestCase):
    def test_resources_get_roles_from_their_v1_path_type_or_owner(self):
        self.assertEqual(roles(LISTING), {
            LIGHT: "<light:/lights/3>",
            DEVICE: "<device:/lights/3>",
            BRIDGE_DEVICE: "<device:bridge>",
            SERVICE: "<entertainment@<device:/lights/3>>",
            "6e6e6e6e-0000-5000-8000-000000000000": "<entertainment@<device:bridge>>",
            ROOM: "<room:/groups/1>",
            "5d5d5d5d-0000-4000-8000-000000000001": "<bridge>",
        })

    def test_an_ambiguous_resource_keeps_its_literal_id(self):
        mapped = roles(LISTING)
        self.assertNotIn(SCRIPT_A, mapped)
        self.assertNotIn(SCRIPT_B, mapped)


class NormalizerTests(unittest.TestCase):
    def setUp(self):
        self.normalizer = Normalizer(roles(LISTING), bridge_id="001788FFFE00FA01",
                                     secrets=["hueess0123456789abcdefghijklmn"])

    def test_known_ids_become_roles_and_new_ids_numbered_placeholders(self):
        value = {"data": [{"rid": NEW_SCENE, "rtype": "scene"},
                          {"rid": LIGHT, "rtype": "light"},
                          {"rid": NEW_SCENE, "rtype": "scene"}],
                 "path": f"/clip/v2/resource/light/{LIGHT}",
                 "other": "4e4e4e4e-2222-4222-8222-222222222222"}
        self.assertEqual(self.normalizer.normalize(value), {
            "data": [{"rid": "<new:1>", "rtype": "scene"},
                     {"rid": "<light:/lights/3>", "rtype": "light"},
                     {"rid": "<new:1>", "rtype": "scene"}],
            "path": "/clip/v2/resource/light/<light:/lights/3>",
            "other": "<new:2>",
        })
        self.assertEqual(self.normalizer.resolve("<new:1>"), NEW_SCENE)
        self.assertEqual(self.normalizer.resolve("/x/<light:/lights/3>/y"), f"/x/{LIGHT}/y")

    def test_keys_tokens_and_lan_details_never_survive(self):
        username = "0f" * 16
        client_key = "A1" * 16
        value = {
            "path": f"/api/{username}/lights",
            "success": {"username": username, "clientkey": client_key},
            "whitelist": {username: {"name": "Hue#iPhone"},
                          "hueess0123456789abcdefghijklmn": {"name": "Essentials"}},
            "ipaddress": "192.168.10.40", "mac": "00:17:88:00:fa:01",
            "mac_address": "00:17:88:01:00:8d:ad:d4",
            "bridgeid": "001788FFFE00FA01", "localtime": "2026-11-30T18:00:00",
            "lastupdated": "2026-11-30T18:00:00Z", "label": "keep me",
        }
        normalized = self.normalizer.normalize(value)
        text = json.dumps(normalized)
        for secret in (username, client_key, "hueess0123456789abcdefghijklmn",
                       "00:17:88:01:00:8d:ad:d4",
                       "192.168.10.40", "00:17:88:00:fa:01", "001788FFFE00FA01"):
            self.assertNotIn(secret, text)
        self.assertEqual(normalized["path"], "/api/<key:1>/lights")
        self.assertEqual(normalized["success"], {"username": "<key:1>", "clientkey": "<key:2>"})
        self.assertEqual(sorted(normalized["whitelist"]), ["<key:1>", "<key:3>"])
        self.assertEqual((normalized["ipaddress"], normalized["mac"], normalized["bridgeid"],
                          normalized["mac_address"]), ("<ip>", "<mac>", "<bridgeid>", "<mac>"))
        self.assertEqual((normalized["localtime"], normalized["lastupdated"]),
                         ("<time>", "<time>"))
        self.assertEqual(normalized["label"], "keep me")
        self.assertEqual(self.normalizer.resolve("<key:2>"), client_key)

    def test_an_unknown_key_resolves_to_the_default_key_and_keeps_its_name(self):
        probe = "ab" * 16
        self.assertEqual(self.normalizer.resolve("/api/<key:7>/config", default_key=probe),
                         f"/api/{probe}/config")
        self.assertEqual(self.normalizer.normalize({"owner": probe}), {"owner": "<key:7>"})
        self.assertEqual(self.normalizer.resolve("<key:8>", default_key=probe), probe)
        self.assertEqual(self.normalizer.normalize("cd" * 16), "<key:8>")

    def test_the_bridge_mac_without_colons_never_survives(self):
        # diyHue's description.xml carries the MAC as the bridge serial number.
        text = self.normalizer.normalize("<serialNumber>00178800fa01</serialNumber>")
        self.assertEqual(text, "<serialNumber><mac></serialNumber>")

    def test_a_key_the_bridge_does_not_know_is_still_replaced(self):
        foreign = "Zq7xR2mWb9TnK4pLs8vYc3HdF6gJ1aE5uQ0oIiXy"
        self.normalizer.add_secrets(request_secrets(f"/api/{foreign}/lights",
                                                    {"hue-application-key": foreign}))
        self.assertEqual(self.normalizer.normalize({"path": f"/api/{foreign}/lights"}),
                         {"path": "/api/<key:1>/lights"})
        self.assertEqual(request_secrets("/api/config", {}), [])
        self.assertEqual(request_secrets("/api/", {}), [])

    def test_home_location_and_client_names_never_survive(self):
        self.normalizer.add_private(["Hue#Owner's iPhone"])
        value = {"config": {"lat": "50.4501N", "long": "30.5234E"},
                 "data": [{"latitude": 50.45, "longitude": 30.52, "type": "geolocation"}],
                 "whitelist": {"x": {"name": "Hue#Owner's iPhone"}},
                 "devicetype": "Hue#Owner's iPhone", "metadata": {"name": "Vapor wave"}}
        self.assertEqual(self.normalizer.normalize(value), {
            "config": {"lat": "<location>", "long": "<location>"},
            "data": [{"latitude": "<location>", "longitude": "<location>",
                      "type": "geolocation"}],
            "whitelist": {"x": {"name": "<client>"}},
            "devicetype": "<client>", "metadata": {"name": "Vapor wave"}})

    def test_a_placeholder_without_a_value_here_is_an_error(self):
        for value in ("/clip/v2/resource/light/<light:/lights/7>", "<new:4>", "<time>",
                      "<bridgeid>", "<ip>", "<mac>", "<location>", "<client>"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.normalizer.resolve({"x": value}, default_key="ab" * 16)

    def test_numbers_and_short_hex_stay(self):
        value = {"bri": 200, "xy": [0.3, 0.3], "color": "ff00aa", "version": "1978545030"}
        self.assertEqual(self.normalizer.normalize(value), value)


class RenumberTests(unittest.TestCase):
    def test_placeholders_restart_from_one_in_order_of_appearance(self):
        value = [{"path": "/api/<key:4>/x", "rid": "<new:9>"},
                 {"rid": "<new:3>", "again": "<new:9>", "key": "<key:2>",
                  "role": "<light:/lights/1>", "<key:4>": 1}]
        self.assertEqual(renumbered(value), [
            {"path": "/api/<key:1>/x", "rid": "<new:1>"},
            {"rid": "<new:2>", "again": "<new:1>", "key": "<key:2>",
             "role": "<light:/lights/1>", "<key:1>": 1}])


class CaptureTests(unittest.TestCase):
    def test_records_are_owner_only_lines_and_stop_at_the_limit(self):
        with tempfile.TemporaryDirectory(prefix="tmp_capture-") as folder:
            path = Path(folder) / "hue-capture.jsonl"
            capture = Capture(path, limit=300)
            capture.record({"kind": "seed", "n": 1})
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            for index in range(20):
                capture.record({"kind": "exchange", "n": index, "pad": "x" * 20})
            lines = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertLessEqual(path.stat().st_size, 300 + 100)
            self.assertEqual(lines[0], {"kind": "seed", "n": 1})
            self.assertEqual(lines[-1], {"kind": "limit", "limit": 300})
            capture.record({"kind": "exchange", "n": 99})
            self.assertEqual(len(path.read_text().splitlines()), len(lines))

    def test_a_failed_write_stops_the_capture_without_raising(self):
        with tempfile.TemporaryDirectory(prefix="tmp_capture-") as folder:
            capture = Capture(Path(folder) / "hue-capture.jsonl", limit=1000)
            with mock.patch("hue_parity.os.write", side_effect=OSError(28, "No space")):
                capture.record({"kind": "seed"})
            self.assertTrue(capture.full)
            capture.record({"kind": "exchange"})
            self.assertEqual(os.path.getsize(Path(folder) / "hue-capture.jsonl"), 0)

    def test_a_planted_link_is_not_followed(self):
        with tempfile.TemporaryDirectory(prefix="tmp_capture-") as folder:
            target = Path(folder) / "elsewhere"
            target.write_text("keep")
            path = Path(folder) / "hue-capture.jsonl"
            path.symlink_to(target)
            Capture(path, limit=1000).record({"kind": "seed"})
            self.assertEqual(target.read_text(), "keep")


if __name__ == "__main__":
    unittest.main()
