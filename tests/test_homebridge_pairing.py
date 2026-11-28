import json
import stat
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
from homebridge_pairing import (  # noqa: E402
    ATTEMPTS,
    CODE_SECONDS,
    HomebridgePairing,
    PairingRefused,
)

KEY, ADAPTER = "b" * 64, "a" * 48
ORIGIN = "http://172.30.250.3:19880"


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class HomebridgePairingTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="tmp_homebridge_pairing_")
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        self.key = self.state / "power-owner-token"
        self.key.write_text(KEY + "\n")
        (self.state / "adapter-token").write_text(ADAPTER + "\n")
        self.clock = Clock()
        self.keys = iter(["c" * 64, "d" * 64])
        self.pairing = self.make()

    def make(self):
        letters = iter("7KQ4M2XD" * 4)
        return HomebridgePairing(self.state, self.key, ORIGIN,
                                 forbidden_file=self.state / "adapter-token",
                                 clock=self.clock, wall_clock=self.clock,
                                 choice=lambda alphabet: next(letters),
                                 new_key=lambda: next(self.keys))

    def test_code_format_and_expiry(self):
        issued = self.pairing.issue()
        self.assertEqual(issued, {"code": "7KQ4-M2XD", "expiresAt": 1000.0 + CODE_SECONDS})
        self.assertEqual(self.pairing.status()["codeExpiresAt"], 1000.0 + CODE_SECONDS)
        self.clock.now += CODE_SECONDS
        with self.assertRaises(PairingRefused):
            self.pairing.pair("7KQ4-M2XD")
        self.assertIsNone(self.pairing.status()["codeExpiresAt"])

    def test_pair_returns_endpoint_and_key_and_records_time(self):
        self.pairing.issue()
        self.assertEqual(self.pairing.pair("7KQ4-M2XD"),
                         {"version": 1, "endpoint": ORIGIN, "token": KEY})
        status = self.pairing.status()
        self.assertEqual((status["paired"], status["pairedAt"], status["address"]),
                         (True, 1000.0, "172.30.250.3"))
        record = self.state / "homebridge-pairing.json"
        self.assertEqual(stat.S_IMODE(record.stat().st_mode), 0o600)
        self.assertNotIn(KEY, record.read_text())

    def test_code_single_use(self):
        self.pairing.issue()
        self.pairing.pair("7KQ4-M2XD")
        with self.assertRaises(PairingRefused):
            self.pairing.pair("7KQ4-M2XD")

    def test_code_normalised(self):
        for typed in ("7kq4 m2xd", " 7KQ4M2XD ", "7kq4-m2xd"):
            with self.subTest(typed=typed):
                self.pairing = self.make()
                self.pairing.issue()
                self.assertEqual(self.pairing.pair(typed)["token"], KEY)

    def test_new_code_replaces_old(self):
        letters = iter("AAAAAAAA" + "BBBBBBBB")
        self.pairing.choice = lambda alphabet: next(letters)
        self.pairing.issue()
        self.pairing.issue()
        with self.assertRaises(PairingRefused):
            self.pairing.pair("AAAA-AAAA")
        self.assertEqual(self.pairing.pair("BBBB-BBBB")["token"], KEY)

    def test_five_wrong_attempts_burn_code(self):
        self.pairing.issue()
        for _ in range(ATTEMPTS):
            with self.assertRaises(PairingRefused):
                self.pairing.pair("2222-2222")
        with self.assertRaises(PairingRefused):
            self.pairing.pair("7KQ4-M2XD")

    def test_repair_while_paired_returns_same_key(self):
        self.pairing.issue()
        self.pairing.pair("7KQ4-M2XD")
        self.pairing.issue()
        self.assertEqual(self.pairing.pair("7KQ4-M2XD")["token"], KEY)
        self.assertEqual(self.key.read_text().strip(), KEY)

    def test_revoke_rotates_key_atomically_0600_and_clears_record(self):
        self.pairing.issue()
        self.pairing.pair("7KQ4-M2XD")
        self.pairing.issue()
        self.clock.now += 5
        self.pairing.revoke()
        self.assertEqual(self.key.read_text().strip(), "c" * 64)
        self.assertEqual(stat.S_IMODE(self.key.stat().st_mode), 0o600)
        status = self.pairing.status(last_seen=1002.0)
        # The last request was signed with the old key: still not paired.
        self.assertEqual((status["paired"], status["codeExpiresAt"]), (False, None))
        self.assertFalse([p for p in self.state.iterdir() if p.name.startswith(".tmp-")])

    def test_revoke_never_writes_the_adapter_token(self):
        self.keys = iter([ADAPTER, "e" * 64])
        self.pairing.revoke()
        self.assertEqual(self.key.read_text().strip(), "e" * 64)

    def test_status_never_contains_key(self):
        self.pairing.issue()
        self.pairing.pair("7KQ4-M2XD")
        self.assertNotIn(KEY, json.dumps(self.pairing.status(last_seen=1001.0,
                                                             authority="homekit")))

    def test_address_names_a_studio_port_that_is_not_the_default(self):
        self.assertEqual(self.pairing.status()["address"], "172.30.250.3")
        other = HomebridgePairing(self.state, self.key, ORIGIN, studio_port=20881)
        self.assertEqual(other.status()["address"], "172.30.250.3:20881")

    def test_no_address_outside_the_core_network(self):
        # The plugin would refuse these: Light Studio offers no code for them.
        for origin in ("http://127.0.0.1:19880", "http://192.168.10.40:19880",
                       "http://172.30.250.1:19880", "http://172.30.250.7:19880"):
            with self.subTest(origin=origin):
                other = HomebridgePairing(self.state, self.key, origin)
                self.assertIsNone(other.status()["address"])

    def test_seen_creates_record_for_upgraded_install(self):
        self.assertFalse(self.pairing.status()["paired"])
        status = self.pairing.status(last_seen=999.0, authority="homekit")
        self.assertEqual((status["paired"], status["pairedAt"], status["lastSeen"]),
                         (True, 999.0, 999.0))
        self.pairing.revoke()
        self.clock.now += 10
        # A request after the revocation is made with the new key: paired again.
        self.assertTrue(self.pairing.status(last_seen=1005.0)["paired"])


if __name__ == "__main__":
    unittest.main()
