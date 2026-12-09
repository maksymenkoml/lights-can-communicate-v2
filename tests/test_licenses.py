"""The license files the repository and the container image carry."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC_DIR = "/usr/share/doc/lights-can-communicate-v2/"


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

    def test_the_vendored_node_license_matches_the_pinned_node_release(self):
        text = (ROOT / "third_party/node/LICENSE").read_text()
        self.assertTrue(text.startswith("Node.js is licensed for use as follows:"))
        pinned = re.search(r"^# Node (\d+\.\d+\.\d+) ", (ROOT / "Dockerfile").read_text(), re.M)
        self.assertIsNotNone(pinned)
        notice = " ".join((ROOT / "NOTICE").read_text().split())
        self.assertIn(f"the LICENSE of Node.js v{pinned.group(1)}", notice)


if __name__ == "__main__":
    unittest.main()
