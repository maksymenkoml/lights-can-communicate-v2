"""Hue client exchanges become comparable records without ids, keys or LAN details."""

import json
import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bridge"))

from hue_parity import (  # noqa: E402
    REPLAY_CLIENT,
    REPLAY_UUID,
    Capture,
    Normalizer,
    body_size,
    mask_credentials,
    renumbered,
    roles,
)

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
    {"id": "7f7f7f7f-0000-4000-8000-000000000001", "type": "behavior_script",
     "configuration_schema": {"$ref": "basic_wake_up_config.json#"}},
    {"id": "7f7f7f7f-0000-4000-8000-000000000002", "type": "behavior_script",
     "configuration_schema": {"$ref": "schedule_config.json#"}},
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
            # diyHue's built-in scripts differ by their configuration schema.
            "7f7f7f7f-0000-4000-8000-000000000001": "<behavior_script:basic_wake_up_config>",
            "7f7f7f7f-0000-4000-8000-000000000002": "<behavior_script:schedule_config>",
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

    def test_a_bound_key_resolves_and_keeps_its_name(self):
        probe = "ab" * 16
        self.normalizer.bind("<key:7>", probe)
        self.assertEqual(self.normalizer.resolve("/api/<key:7>/config"), f"/api/{probe}/config")
        self.assertEqual(self.normalizer.normalize({"owner": probe}), {"owner": "<key:7>"})
        self.assertEqual(self.normalizer.normalize("cd" * 16), "<key:1>")
        # A key the fixture does not bind is never replaced by a valid one.
        for value in ("<key:2>", "<key:unknown>"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.normalizer.resolve(value)

    def test_the_bridge_mac_without_colons_never_survives(self):
        # diyHue's description.xml carries the MAC as the bridge serial number.
        text = self.normalizer.normalize("<serialNumber>00178800fa01</serialNumber>")
        self.assertEqual(text, "<serialNumber><mac></serialNumber>")

    def test_keys_the_bridge_does_not_know_are_masked_in_their_exchange_only(self):
        foreign = "Zq7xR2mWb9TnK4pLs8vYc3HdF6gJ1aE5uQ0oIiXy"
        known = "0f" * 16
        request = {"path": f"/api/{foreign}/lights/1",
                   "headers": {"hue-application-key": "1", "User-Agent": "Dart/3.13"}}
        masked, echoes = mask_credentials(request, known={known})
        self.assertEqual(masked, {"path": "/api/<key:unknown>/lights/1",
                                  "headers": {"hue-application-key": "<key:unknown>",
                                              "User-Agent": "Dart/3.13"}})
        self.assertEqual(echoes, {foreign})
        response = {"body": [{"error": {"address": "/lights/1",
                                        "description": f"unauthorized user {foreign}"}}]}
        self.assertEqual(self.normalizer.normalize(response, local=echoes), {
            "body": [{"error": {"address": "/lights/1",
                                "description": "unauthorized user <key:unknown>"}}]})
        # The normalizer keeps no state for them.
        self.assertEqual(self.normalizer.keys, {})
        mine = {"path": f"/api/{known}/config", "headers": {}}
        self.assertEqual(mask_credentials(mine, known={known}), (mine, set()))
        for path in ("/api/config", "/api/", "/clip/v2/resource"):
            self.assertEqual(mask_credentials({"path": path}, known=set()),
                             ({"path": path}, set()))

    def test_masking_a_rejected_key_never_changes_the_route(self):
        request = {"path": "/clip/v2/resource/light",
                   "headers": {"hue-application-key": "resource"}}
        masked, echoes = mask_credentials(request, known=set())
        self.assertEqual(masked["path"], "/clip/v2/resource/light")
        self.assertEqual(masked["headers"]["hue-application-key"], "<key:unknown>")
        # Only a key long enough to be a real one is looked for in the answer.
        self.assertEqual(echoes, set())

    def test_overlapping_rejected_keys_mask_the_longest_echo_whole(self):
        long_key = "Zq7xR2mWb9TnK4pLs8vYc3HdF6gJ1aE5uQ0oIiXy"
        request = {"path": f"/api/{long_key}/lights",
                   "headers": {"hue-application-key": long_key[:16]}}
        _, echoes = mask_credentials(request, known=set())
        self.assertEqual(echoes, {long_key, long_key[:16]})
        # Literal matching: a rejected key never enters the process-wide regex cache.
        with mock.patch("hue_parity.re.compile", side_effect=AssertionError("compiled")):
            for _ in range(20):
                self.assertEqual(
                    self.normalizer.normalize(f"user {long_key} or {long_key[:16]}x",
                                              local=echoes),
                    "user <key:unknown> or <key:unknown>x")

    def test_masking_a_long_body_takes_linear_work(self):
        repeated, absent = "A" * 15 + "z", "A" * 16
        body = repeated * 262144
        started = time.monotonic()
        masked = self.normalizer.normalize(body, local=(repeated, absent))
        self.assertEqual(masked, "<key:unknown>" * 262144)
        self.assertLess(time.monotonic() - started, 2)

    def test_a_rejected_key_too_long_to_be_one_is_not_recorded(self):
        request = {"path": "/clip/v2/resource/light",
                   "headers": {"hue-application-key": "x" * 300}}
        self.assertIsNone(mask_credentials(request, known=set()))

    def test_ids_in_the_user_agent_take_no_session_numbers(self):
        agent = "HueSync/1.0 (9e9e9e9e-1111-4111-8111-111111111111)"
        masked, _ = mask_credentials({"path": "/api/config", "headers": {"User-Agent": agent}},
                                     known=set())
        self.assertEqual(masked["headers"]["User-Agent"], "HueSync/1.0 (<uuid>)")
        self.normalizer.normalize(masked)
        self.assertEqual(self.normalizer.new, {})
        self.assertEqual(self.normalizer.resolve(masked["headers"]["User-Agent"]),
                         f"HueSync/1.0 ({REPLAY_UUID})")

    def test_new_placeholders_take_the_lowest_free_number(self):
        self.normalizer.bind("<key:3>", "ab" * 16)
        self.assertEqual(self.normalizer.normalize(["cd" * 16, "ef" * 16, "12" * 16]),
                         ["<key:1>", "<key:2>", "<key:4>"])

    def test_a_session_stops_growing_at_its_table_limit(self):
        normalizer = Normalizer({}, table_limit=3)
        ids = [f"9e9e9e9e-1111-4111-8111-11111111111{n}" for n in range(4)]
        self.assertEqual(normalizer.normalize(ids[:3]), ["<new:1>", "<new:2>", "<new:3>"])
        with self.assertRaises(OverflowError):
            normalizer.normalize(ids[3])

    def test_home_location_and_client_names_never_survive(self):
        self.normalizer.add_private(["Hue#Owner's iPhone"])
        value = {"config": {"lat": "50.4501N", "long": "30.5234E"},
                 "data": [{"latitude": 50.45, "longitude": 30.52, "type": "geolocation"}],
                 "whitelist": {"x": {"name": "Hue#Owner's iPhone"}},
                 # A pairing outside the window names a client the bridge never adds.
                 "devicetype": "Hue#Stranger's iPad", "metadata": {"name": "Vapor wave"}}
        self.assertEqual(self.normalizer.normalize(value), {
            "config": {"lat": "<location>", "long": "<location>"},
            "data": [{"latitude": "<location>", "longitude": "<location>",
                      "type": "geolocation"}],
            "whitelist": {"x": {"name": "<client>"}},
            "devicetype": "<client>", "metadata": {"name": "Vapor wave"}})

    def test_a_placeholder_without_a_value_here_is_an_error(self):
        for value in ("/clip/v2/resource/light/<light:/lights/7>", "<new:4>", "<time>",
                      "<bridgeid>", "<ip>", "<mac>", "<location>"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.normalizer.resolve({"x": value})

    def test_a_client_name_replays_as_one_fixed_name(self):
        self.assertEqual(self.normalizer.resolve({"devicetype": "<client>"}),
                         {"devicetype": REPLAY_CLIENT})

    def test_numbers_and_short_hex_stay(self):
        value = {"bri": 200, "xy": [0.3, 0.3], "color": "ff00aa", "version": "1978545030"}
        self.assertEqual(self.normalizer.normalize(value), value)


class BodySizeTests(unittest.TestCase):
    def test_the_size_comes_from_the_headers_without_reading_the_body(self):
        self.assertEqual(body_size(512, ""), 512)
        self.assertEqual(body_size(None, ""), 0)
        # A chunked body has no length short of reading it: not recorded.
        self.assertIsNone(body_size(None, "chunked"))
        self.assertIsNone(body_size(None, "gzip, Chunked"))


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
            self.assertLessEqual(path.stat().st_size, 300)
            self.assertEqual(lines[0], {"kind": "seed", "n": 1})
            self.assertEqual(lines[-1], {"kind": "limit", "limit": 300})
            capture.record({"kind": "exchange", "n": 99})
            self.assertEqual(len(path.read_text().splitlines()), len(lines))

    def test_a_full_capture_stays_full_after_a_restart(self):
        with tempfile.TemporaryDirectory(prefix="tmp_capture-") as folder:
            path = Path(folder) / "hue-capture.jsonl"
            first = Capture(path, limit=200)
            while not first.full:
                first.record({"kind": "exchange", "pad": "x" * 30})
            size = path.stat().st_size
            again = Capture(path, limit=200)
            again.record({"kind": "seed"})
            self.assertTrue(again.full)
            self.assertEqual(path.stat().st_size, size)
            self.assertLessEqual(size, 200)

    def test_a_short_write_leaves_only_complete_records(self):
        with tempfile.TemporaryDirectory(prefix="tmp_capture-") as folder:
            path = Path(folder) / "hue-capture.jsonl"
            capture = Capture(path, limit=1000)
            capture.record({"kind": "seed"})
            size = path.stat().st_size
            real = os.write
            calls = []

            def short(handle, data):
                calls.append(len(data))
                if len(calls) == 1:
                    return real(handle, data[:5])
                raise OSError(28, "No space")
            with mock.patch("hue_parity.os.write", side_effect=short):
                capture.record({"kind": "exchange", "n": 1})
            self.assertTrue(capture.full)
            self.assertEqual(path.stat().st_size, size)
            self.assertEqual(len(calls), 2)

    def test_a_planted_fifo_neither_blocks_nor_receives(self):
        with tempfile.TemporaryDirectory(prefix="tmp_capture-") as folder:
            path = Path(folder) / "hue-capture.jsonl"
            os.mkfifo(path)
            capture = Capture(path, limit=1000)
            capture.record({"kind": "seed"})
            self.assertTrue(capture.full)
            self.assertTrue(stat.S_ISFIFO(os.lstat(path).st_mode))

    def test_a_stopped_capture_says_why_in_its_file(self):
        with tempfile.TemporaryDirectory(prefix="tmp_capture-") as folder:
            path = Path(folder) / "hue-capture.jsonl"
            capture = Capture(path, limit=1000)
            capture.record({"kind": "seed"})
            capture.stop("too many ids")
            capture.record({"kind": "exchange"})
            lines = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual(lines, [{"kind": "seed"},
                                     {"kind": "stopped", "reason": "too many ids"}])
            self.assertTrue(capture.full)

    def test_a_failed_close_while_stopping_never_raises(self):
        with tempfile.TemporaryDirectory(prefix="tmp_capture-") as folder:
            capture = Capture(Path(folder) / "hue-capture.jsonl", limit=1000)
            capture.record({"kind": "seed"})
            real = os.close

            def failing(handle):
                real(handle)
                raise OSError(5, "I/O error")
            with mock.patch("hue_parity.os.close", side_effect=failing):
                capture.stop("too many ids")
            self.assertTrue(capture.full)

    def test_stopping_never_creates_a_capture_file(self):
        with tempfile.TemporaryDirectory(prefix="tmp_capture-") as folder:
            path = Path(folder) / "hue-capture.jsonl"
            Capture(path, limit=1000).stop("too many ids")
            self.assertFalse(path.exists())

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
