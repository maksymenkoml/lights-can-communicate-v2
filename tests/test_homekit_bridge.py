import io
import json
import re
import stat
import sys
import tarfile
import unittest
import unittest.mock
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
import homekit_bridge  # noqa: E402


class SetupUriTests(unittest.TestCase):
    # Vectors from @homebridge/hap-nodejs 2.3.0 Accessory.setupURI() (category BRIDGE).
    def test_setup_uri_matches_hap_nodejs(self):
        self.assertEqual(homekit_bridge.setup_uri("031-45-154", "ABCD"), "X-HM://0023ISYWYABCD")
        self.assertEqual(homekit_bridge.setup_uri("999-99-998", "0A1B"), "X-HM://00254GWLA0A1B")

    def test_setup_uri_is_padded_to_nine(self):
        uri = homekit_bridge.setup_uri("000-00-001", "ZZ99")
        self.assertEqual(uri, "X-HM://0023GXK3LZZ99")
        self.assertEqual(len(uri) - len("X-HM://") - 4, 9)


class QrRowsTests(unittest.TestCase):
    def test_qr_rows_square_and_decodes_size(self):
        rows = homekit_bridge.qr_rows("X-HM://0023ISYWYABCD")
        self.assertEqual(len(rows), len(rows[0]))
        self.assertEqual((len(rows) - 21) % 4, 0)  # a valid QR size (version 1 or more)
        self.assertTrue(all(set(row) <= {"0", "1"} for row in rows))
        # Finder pattern in the top-left corner.
        self.assertEqual(rows[0][:7], "1111111")
        self.assertEqual(rows[1][:7], "1000001")


KEY = "b" * 64
ADDRESS = "192.168.1.40"


def private(path):
    return stat.S_IMODE(path.stat().st_mode) == 0o600


class BridgeFolderTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="tmp_homekit_bridge_")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dir = self.root / "homekit"
        self.key = self.root / "power-owner-token"
        self.key.write_text(KEY + "\n")

    def config(self):
        return json.loads((self.dir / "config.json").read_text())

    def accessory_info(self, paired, pin="031-45-154", setup_id="ABCD"):
        username = self.config()["bridge"]["username"].replace(":", "")
        persist = self.dir / "persist"
        persist.mkdir(exist_ok=True)
        clients = {"11111111-2222-3333-4444-555555555555": "ab" * 32} if paired else {}
        (persist / f"AccessoryInfo.{username}.json").write_text(json.dumps({
            "displayName": "Lights Can Communicate", "category": 2, "pincode": pin,
            "signSk": "cd" * 64, "signPk": "ef" * 32, "pairedClients": clients,
            "pairedClientsPermission": {}, "configVersion": 1, "setupID": setup_id}))

    def test_identity_is_private_and_bound(self):
        homekit_bridge.create_identity(self.dir, ADDRESS)
        self.assertTrue(private(self.dir / "config.json"))
        bridge = self.config()["bridge"]
        self.assertEqual(bridge["bind"], [ADDRESS])
        self.assertEqual(bridge["port"], homekit_bridge.HAP_PORT)
        self.assertEqual(homekit_bridge.HAP_PORT, 51826)
        self.assertEqual(bridge["advertiser"], "ciao")
        self.assertRegex(bridge["username"], r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$")
        self.assertEqual(int(bridge["username"][:2], 16) & 0b11, 0b10)  # local, unicast
        self.assertRegex(bridge["pin"], r"^\d{3}-\d{2}-\d{3}$")
        self.assertEqual(self.config()["plugins"], [homekit_bridge.PLUGIN])
        self.assertEqual([p["platform"] for p in self.config()["platforms"]],
                         [homekit_bridge.PLATFORM])

    def test_identity_never_reuses(self):
        homekit_bridge.create_identity(self.dir, ADDRESS)
        other = self.root / "other"
        homekit_bridge.create_identity(other, ADDRESS)
        first, second = self.config()["bridge"], json.loads(
            (other / "config.json").read_text())["bridge"]
        self.assertNotEqual(first["username"], second["username"])
        self.assertNotEqual(first["pin"], second["pin"])

    def test_identity_avoids_trivial_pins(self):
        for _ in range(200):
            homekit_bridge.create_identity(self.dir, ADDRESS)
            digits = self.config()["bridge"]["pin"].replace("-", "")
            self.assertNotEqual(len(set(digits)), 1)
            self.assertNotIn(digits, ("12345678", "87654321"))

    def test_apply_address_keeps_identity(self):
        homekit_bridge.create_identity(self.dir, ADDRESS)
        before = self.config()["bridge"]
        homekit_bridge.apply_address(self.dir, "192.168.1.41")
        after = self.config()["bridge"]
        self.assertEqual(after["bind"], ["192.168.1.41"])
        self.assertEqual({k: v for k, v in after.items() if k != "bind"},
                         {k: v for k, v in before.items() if k != "bind"})
        self.assertTrue(private(self.dir / "config.json"))

    def test_credentials_rewritten_after_key_change(self):
        homekit_bridge.create_identity(self.dir, ADDRESS)
        homekit_bridge.write_credentials(self.dir, self.key, 19880)
        path = self.dir / homekit_bridge.CREDENTIALS
        self.assertEqual(json.loads(path.read_text()),
                         {"version": 1, "endpoint": "http://127.0.0.1:19880", "token": KEY})
        self.assertTrue(private(path))
        self.key.write_text("c" * 64 + "\n")
        homekit_bridge.write_credentials(self.dir, self.key, 19880)
        self.assertEqual(json.loads(path.read_text())["token"], "c" * 64)

    def test_state_unconfigured(self):
        self.assertEqual(homekit_bridge.bridge_state(self.dir),
                         {"configured": False, "paired": False,
                          "setupCode": None, "setupUri": None})

    def test_state_without_accessory_info(self):
        homekit_bridge.create_identity(self.dir, ADDRESS)
        self.assertEqual(homekit_bridge.bridge_state(self.dir),
                         {"configured": True, "paired": False,
                          "setupCode": None, "setupUri": None})

    def test_state_unpaired_shows_code(self):
        homekit_bridge.create_identity(self.dir, ADDRESS)
        self.accessory_info(paired=False)
        self.assertEqual(homekit_bridge.bridge_state(self.dir),
                         {"configured": True, "paired": False, "setupCode": "031-45-154",
                          "setupUri": "X-HM://0023ISYWYABCD"})

    def test_state_paired_hides_code(self):
        homekit_bridge.create_identity(self.dir, ADDRESS)
        self.accessory_info(paired=True)
        self.assertEqual(homekit_bridge.bridge_state(self.dir),
                         {"configured": True, "paired": True,
                          "setupCode": None, "setupUri": None})

    def test_state_never_contains_keys(self):
        homekit_bridge.create_identity(self.dir, ADDRESS)
        homekit_bridge.write_credentials(self.dir, self.key, 19880)
        self.accessory_info(paired=False)
        text = json.dumps(homekit_bridge.bridge_state(self.dir))
        for secret in (KEY, "cd" * 64, "ef" * 32):
            self.assertNotIn(secret, text)
        self.assertIsNone(re.search(r"[0-9a-f]{32}", text))


CHILD = "0E:C3:E8:34:65:9F"
OTHER = "0E:D1:C6:B1:99:40"


def backup_config(platforms=None):
    if platforms is None:
        platforms = [
            {"platform": "Govee", "name": "Govee",
             "_bridge": {"name": "Govee 3232", "username": OTHER, "port": 38058}},
            {"platform": "LightsCanCommunicateV2", "name": "Lights Can Communicate v2",
             "_bridge": {"name": "Govee 3232", "username": CHILD, "port": 38057,
                         "pin": "031-45-154"}},
        ]
    return {"bridge": {"name": "Homebridge 5900", "username": "0E:46:77:E3:59:00",
                       "port": 51690, "pin": "111-22-333"}, "platforms": platforms}


ACCESSORY_INFO = {"displayName": "Govee 3232", "category": 2, "pincode": "031-45-154",
                  "signSk": "cd" * 64, "signPk": "ef" * 32,
                  "pairedClients": {"11111111-2222-3333-4444-555555555555": "ab" * 32},
                  "pairedClientsPermission": {}, "configVersion": 3, "setupID": "ABCD"}


def build_backup(path, members=None, *, prefix="storage/", skip=(), links=()):
    if members is None:
        members = {
            "config.json": json.dumps(backup_config()),
            "persist/AccessoryInfo.0EC3E834659F.json": json.dumps(ACCESSORY_INFO),
            "persist/IdentifierCache.0EC3E834659F.json": json.dumps({"cache": {"x": 1}}),
            "accessories/cachedAccessories.0EC3E834659F": json.dumps([{"UUID": "u1"}]),
            "persist/AccessoryInfo.0ED1C6B19940.json": json.dumps({"other": True}),
            "accessories/cachedAccessories.0ED1C6B19940": json.dumps([{"UUID": "o1"}]),
        }
    with tarfile.open(path, "w:gz") as archive:
        info = tarfile.TarInfo("info.json")
        data = b'{"timestamp":"x"}'
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
        for name, text in members.items():
            if name in skip:
                continue
            data = text.encode() if isinstance(text, str) else text
            info = tarfile.TarInfo(prefix + name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        for name, target in links:
            info = tarfile.TarInfo(prefix + name)
            info.type = tarfile.SYMTYPE
            info.linkname = target
            archive.addfile(info)


class ImportTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="tmp_homekit_import_")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dir = self.root / "homekit"
        self.archive = self.root / "backup.tar.gz"

    def staged(self, name):
        return self.dir / homekit_bridge.STAGED / name

    def refused(self, code):
        with self.assertRaises(homekit_bridge.ImportRefused) as caught:
            homekit_bridge.stage_import(self.dir, self.archive, ADDRESS)
        self.assertEqual(caught.exception.code, code)
        self.assertFalse((self.dir / homekit_bridge.STAGED).exists())
        self.assertFalse((self.dir / homekit_bridge.PENDING).exists())

    def test_import_takes_the_plugin_child_bridge(self):
        build_backup(self.archive)
        homekit_bridge.stage_import(self.dir, self.archive, ADDRESS)
        bridge = json.loads(self.staged("config.json").read_text())["bridge"]
        self.assertEqual(bridge["username"], CHILD)
        self.assertEqual(bridge["pin"], "031-45-154")
        self.assertEqual(bridge["name"], "Govee 3232")
        self.assertEqual(bridge["bind"], [ADDRESS])
        self.assertEqual(bridge["port"], homekit_bridge.HAP_PORT)
        self.assertEqual(json.loads(self.staged(
            "persist/AccessoryInfo.0EC3E834659F.json").read_text()), ACCESSORY_INFO)
        self.assertEqual(json.loads(self.staged(
            "persist/IdentifierCache.0EC3E834659F.json").read_text()), {"cache": {"x": 1}})
        self.assertEqual(json.loads(self.staged("accessories/cachedAccessories").read_text()),
                         [{"UUID": "u1"}])
        self.assertFalse(self.staged("persist/AccessoryInfo.0ED1C6B19940.json").exists())
        for path in (self.dir / homekit_bridge.STAGED).rglob("*"):
            if path.is_file():
                self.assertTrue(private(path), path)
        self.assertTrue((self.dir / homekit_bridge.PENDING).exists())
        self.assertFalse((self.dir / "config.json").exists())  # live files untouched

    def test_import_accepts_dot_prefix(self):
        build_backup(self.archive, prefix="./storage/")
        homekit_bridge.stage_import(self.dir, self.archive, ADDRESS)
        self.assertTrue(self.staged("config.json").exists())

    def test_import_refuses_unknown(self):
        build_backup(self.archive, {"config.json": json.dumps(backup_config(
            [{"platform": "Govee", "_bridge": {"username": OTHER}}]))})
        self.refused("no-plugin")

    def test_import_refuses_plugin_on_main_bridge(self):
        build_backup(self.archive, {"config.json": json.dumps(backup_config(
            [{"platform": "LightsCanCommunicateV2", "name": "x"}]))})
        self.refused("no-plugin")

    def test_import_refuses_missing_keys(self):
        build_backup(self.archive, skip=("persist/AccessoryInfo.0EC3E834659F.json",))
        self.refused("no-identity")

    def test_import_refuses_missing_identifier_cache(self):
        build_backup(self.archive, skip=("persist/IdentifierCache.0EC3E834659F.json",))
        self.refused("no-identity")

    def test_import_refuses_when_paired(self):
        homekit_bridge.create_identity(self.dir, ADDRESS)
        name = json.loads((self.dir / "config.json").read_text())["bridge"]["username"]
        (self.dir / "persist").mkdir()
        (self.dir / "persist" / f"AccessoryInfo.{name.replace(':', '')}.json").write_text(
            json.dumps(ACCESSORY_INFO))
        build_backup(self.archive)
        self.refused("paired")

    def test_import_ignores_traversal_and_links(self):
        build_backup(self.archive, skip=("persist/AccessoryInfo.0EC3E834659F.json",),
                     links=(("persist/AccessoryInfo.0EC3E834659F.json", "/etc/passwd"),))
        self.refused("no-identity")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["backup.tar.gz"])

    def test_import_traversal_names_are_not_used(self):
        members = {"../config.json": json.dumps(backup_config())}
        build_backup(self.archive, members, prefix="storage/")
        self.refused("not-a-backup")

    def test_import_refuses_not_gzip(self):
        self.archive.write_bytes(b"PK\x03\x04 not a tar")
        self.refused("not-a-backup")

    def test_import_refuses_broken_config(self):
        build_backup(self.archive, {"config.json": "{not json"})
        self.refused("not-a-backup")

    def test_member_size_cap(self):
        members = {
            "config.json": json.dumps(backup_config()),
            "persist/AccessoryInfo.0EC3E834659F.json": json.dumps(ACCESSORY_INFO),
            "persist/IdentifierCache.0EC3E834659F.json": b" " * (homekit_bridge.MEMBER_LIMIT + 1),
        }
        build_backup(self.archive, members)
        self.refused("too-large")

    def test_import_refuses_a_username_that_is_not_a_mac(self):
        bad = "X/../../../../ANY"
        config = backup_config([{"platform": "LightsCanCommunicateV2",
                                 "_bridge": {"name": "x", "username": bad}}])
        build_backup(self.archive, {
            "config.json": json.dumps(config),
            f"persist/AccessoryInfo.{bad}.json": json.dumps(ACCESSORY_INFO),
            f"persist/IdentifierCache.{bad}.json": "{}"})
        self.refused("not-a-backup")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["backup.tar.gz"])

    def test_import_refuses_a_malformed_pin(self):
        info = {**ACCESSORY_INFO, "pincode": "12345678"}
        build_backup(self.archive, {
            "config.json": json.dumps(backup_config()),
            "persist/AccessoryInfo.0EC3E834659F.json": json.dumps(info),
            "persist/IdentifierCache.0EC3E834659F.json": "{}"})
        self.refused("no-identity")

    def test_import_refuses_a_non_text_name(self):
        config = backup_config()
        config["platforms"][1]["_bridge"]["name"] = {"x": 1}
        build_backup(self.archive, {
            "config.json": json.dumps(config),
            "persist/AccessoryInfo.0EC3E834659F.json": json.dumps(ACCESSORY_INFO),
            "persist/IdentifierCache.0EC3E834659F.json": "{}"})
        self.refused("not-a-backup")

    def identity_backup(self, info=None, cache='{"cache": {"x": 1}}', accessories=None):
        members = {
            "config.json": json.dumps(backup_config()),
            "persist/AccessoryInfo.0EC3E834659F.json": json.dumps(info or ACCESSORY_INFO),
            "persist/IdentifierCache.0EC3E834659F.json": cache,
        }
        if accessories is not None:
            members["accessories/cachedAccessories.0EC3E834659F"] = accessories
        build_backup(self.archive, members)

    def test_import_refuses_unusable_signing_keys(self):
        for change in ({"signSk": True}, {"signSk": "zz" * 64}, {"signSk": "cd" * 32},
                       {"signPk": None}, {"signPk": "ef" * 31}):
            with self.subTest(change=change):
                self.identity_backup({**ACCESSORY_INFO, **change})
                self.refused("no-identity")

    def test_import_refuses_broken_caches(self):
        self.identity_backup(cache="[]")
        self.refused("no-identity")
        for cache in ("{}", '{"cache": null}', '{"cache": {"a": "1"}}'):
            with self.subTest(cache=cache):
                self.identity_backup(cache=cache)
                self.refused("no-identity")
        self.identity_backup(accessories='{"not": "a list"}')
        self.refused("no-identity")

    def test_import_bounds_decoded_containers(self):
        for item in ("{}", "[]"):
            with self.subTest(item=item):
                many = "[" + ",".join([item] * (homekit_bridge.OBJECT_LIMIT + 1)) + "]"
                self.identity_backup(accessories=many)
                self.refused("too-large")
        duplicates = "{" + ",".join(['"a": [[]]'] * homekit_bridge.OBJECT_LIMIT) + "}"
        self.identity_backup(cache=duplicates)
        self.refused("too-large")

    def test_tar_metadata_counts_against_the_limits(self):
        with tarfile.open(self.archive, "w:gz", format=tarfile.PAX_FORMAT) as archive:
            info = tarfile.TarInfo("storage/config.json")
            data = json.dumps(backup_config()).encode()
            info.size = len(data)
            info.pax_headers = {"comment": "x" * (homekit_bridge.METADATA_LIMIT + 1)}
            archive.addfile(info, io.BytesIO(data))
        self.refused("too-large")

    def test_decompressed_size_is_bounded(self):
        build_backup(self.archive, {"config.json": json.dumps(backup_config()),
                                    "other.bin": b"\0" * (2 * 1024 * 1024)})
        with unittest.mock.patch.object(homekit_bridge, "ARCHIVE_LIMIT", 1024 * 1024):
            self.refused("too-large")

    def test_staging_leaves_no_partial_folder(self):
        build_backup(self.archive)
        homekit_bridge.stage_import(self.dir, self.archive, ADDRESS)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()),
                         [homekit_bridge.PENDING, homekit_bridge.STAGED])

    def test_stage_new_fresh_identity(self):
        homekit_bridge.stage_new(self.dir, ADDRESS)
        bridge = json.loads(self.staged("config.json").read_text())["bridge"]
        self.assertEqual(bridge["bind"], [ADDRESS])
        self.assertTrue((self.dir / homekit_bridge.PENDING).exists())
        self.assertFalse((self.dir / "config.json").exists())

    def test_no_new_staging_while_a_move_is_pending(self):
        homekit_bridge.stage_new(self.dir, ADDRESS)
        before = self.staged("config.json").read_text()
        build_backup(self.archive)
        for stage in (lambda: homekit_bridge.stage_import(self.dir, self.archive, ADDRESS),
                      lambda: homekit_bridge.stage_new(self.dir, ADDRESS)):
            with self.assertRaises(homekit_bridge.ImportRefused) as caught:
                stage()
            self.assertEqual(caught.exception.code, "pending")
        self.assertEqual(self.staged("config.json").read_text(), before)



class AppleHomeTests(unittest.TestCase):
    setUp = BridgeFolderTests.setUp
    config = BridgeFolderTests.config
    accessory_info = BridgeFolderTests.accessory_info

    def state(self, authority="homekit", external=False, reachable=True, active=False):
        asked = []

        def is_active():
            asked.append(True)
            return active

        state = homekit_bridge.apple_home(self.dir, authority=authority, external=external,
                                          reachable=lambda: reachable, active=is_active)
        self.asked_active = bool(asked)
        return state

    def test_activity_is_checked_only_for_an_unpaired_bridge(self):
        homekit_bridge.create_identity(self.dir, ADDRESS)
        self.accessory_info(paired=True)
        self.state(active=True)
        self.assertFalse(self.asked_active)
        self.state(authority="owner")
        self.assertFalse(self.asked_active)

    def test_a_running_external_plugin_offers_the_move_over_an_unpaired_bridge(self):
        homekit_bridge.create_identity(self.dir, ADDRESS)
        self.accessory_info(paired=False)
        self.assertEqual(self.state(external=True, active=True, reachable=False),
                         {"state": "external"})
        self.accessory_info(paired=True)
        self.assertEqual(self.state(external=True, active=True), {"state": "added"})

    def test_off_without_the_homekit_authority(self):
        homekit_bridge.create_identity(self.dir, ADDRESS)
        self.assertEqual(self.state(authority="owner"), {"state": "off"})

    def test_external_plugin_before_the_move(self):
        self.assertEqual(self.state(external=True), {"state": "external"})

    def test_waiting_while_a_move_is_pending(self):
        homekit_bridge.stage_new(self.dir, ADDRESS)
        self.assertEqual(self.state(external=True), {"state": "waiting"})

    def test_not_running_when_the_port_is_closed(self):
        homekit_bridge.create_identity(self.dir, ADDRESS)
        self.accessory_info(paired=False)
        self.assertEqual(self.state(reachable=False),
                         {"state": "not-running", "reason": "See the container log."})

    def test_starting_before_the_container_creates_the_identity(self):
        self.assertEqual(self.state(), {"state": "not-running", "reason": "Starting."})

    def test_not_added_shows_code_and_qr(self):
        homekit_bridge.create_identity(self.dir, ADDRESS)
        self.accessory_info(paired=False)
        state = self.state()
        self.assertEqual(sorted(state), ["qr", "setupCode", "state"])
        self.assertEqual(state["state"], "not-added")
        self.assertEqual(state["setupCode"], "031-45-154")
        self.assertEqual(state["qr"], homekit_bridge.qr_rows("X-HM://0023ISYWYABCD"))

    def test_starting_before_homebridge_wrote_its_identity(self):
        homekit_bridge.create_identity(self.dir, ADDRESS)
        self.assertEqual(self.state(), {"state": "not-running", "reason": "Starting."})

    def test_added_when_paired(self):
        homekit_bridge.create_identity(self.dir, ADDRESS)
        self.accessory_info(paired=True)
        self.assertEqual(self.state(), {"state": "added"})


if __name__ == "__main__":
    unittest.main()
