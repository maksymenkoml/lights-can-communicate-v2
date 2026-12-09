"""The license files the repository and the container image carry."""

import hashlib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC_DIR = "/usr/share/doc/lights-can-communicate-v2/"
# The reviewed LICENSE file of each Node.js release the image has pinned. A new pin
# needs its release in third_party/node/VERSION, its LICENSE next to it and its
# digest here.
NODE_LICENSE_SHA256 = {
    "24.22.3": "5888dbb9a1d2b18f2c3e6c5f6af1b39de658372b402a0577b002777f14c62ace",
}


class LicenseFilesTest(unittest.TestCase):
    def test_the_project_license_is_apache_2(self):
        text = (ROOT / "LICENSE").read_text()
        self.assertIn("Apache License", text)
        self.assertIn("Version 2.0, January 2004", text)

    def test_the_image_ships_the_license_notice_and_node_license(self):
        dockerfile = (ROOT / "Dockerfile").read_text()
        self.assertIn(f"COPY LICENSE NOTICE {DOC_DIR}\n", dockerfile)
        self.assertIn(f"COPY third_party/node/LICENSE {DOC_DIR}node-LICENSE\n", dockerfile)
        self.assertNotIn("third_party", (ROOT / ".dockerignore").read_text())

    def test_checkouts_keep_the_vendored_node_files_byte_for_byte(self):
        # With core.autocrlf a text file could get CRLF: the build's version check and
        # the license digest both read these bytes.
        attributes = (ROOT / ".gitattributes").read_text().splitlines()
        self.assertIn("third_party/node/** -text", attributes)

    def test_the_vendored_node_license_matches_the_pinned_node_release(self):
        dockerfile = (ROOT / "Dockerfile").read_text()
        version = (ROOT / "third_party/node/VERSION").read_text().strip()
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        self.assertIn("COPY third_party/node/VERSION /tmp/node-version\n", dockerfile)
        self.assertIn('RUN test "$(node --version)" = "v$(cat /tmp/node-version)"', dockerfile)
        self.assertIn(version, NODE_LICENSE_SHA256)
        data = (ROOT / "third_party/node/LICENSE").read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), NODE_LICENSE_SHA256[version])
        notice = " ".join((ROOT / "NOTICE").read_text().split())
        self.assertIn(f"the LICENSE of Node.js v{version}", notice)

if __name__ == "__main__":
    unittest.main()
