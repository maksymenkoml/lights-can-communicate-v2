import sys
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
