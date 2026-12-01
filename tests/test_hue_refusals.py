"""Requests outside the Hue contract: observed, and refused only when enforced."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bridge"))

from hue_contract import CONTRACT  # noqa: E402
from hue_refusals import Refusals, hue_path, refusal  # noqa: E402

ELEMENT_PARAM = "/api/<string:username>/<string:resource>/<string:resourceid>/<string:param>/"
ELEMENT = "/api/<string:username>/<string:resource>/<string:resourceid>"
V2_ITEM = "/clip/v2/resource/<string:resource>/<string:resourceid>"


class SupportTests(unittest.TestCase):
    def setUp(self):
        self.refusals = Refusals(CONTRACT)

    def test_supported_routes_and_requests_pass(self):
        self.assertTrue(self.refusals.supported(V2_ITEM, "PUT", {}))
        self.assertTrue(self.refusals.supported("/api/config", "GET", {}))
        self.assertTrue(self.refusals.supported("/api/config", "HEAD", {}))
        self.assertTrue(self.refusals.supported(ELEMENT, "OPTIONS", {}))
        # A pairing removal is supported although its generic route is not.
        whitelist = {"username": "k", "resource": "config", "resourceid": "whitelist",
                     "param": "u"}
        self.assertTrue(self.refusals.supported(ELEMENT_PARAM, "DELETE", whitelist))
        self.assertFalse(self.refusals.supported(
            ELEMENT_PARAM, "DELETE", {**whitelist, "resource": "groups", "resourceid": "1"}))

    def test_unsupported_routes_and_unrouted_requests(self):
        self.assertFalse(self.refusals.supported(ELEMENT_PARAM, "PUT", {}))
        self.assertFalse(self.refusals.supported(ELEMENT, "GET", {}))
        self.assertFalse(self.refusals.supported(None, "PUT", {}))

    def test_hue_paths(self):
        self.assertTrue(hue_path("/api/key/lights/1/state"))
        self.assertTrue(hue_path("/api"))
        self.assertTrue(hue_path("/clip/v2/resource/light/1"))
        self.assertFalse(hue_path("/probe/link"))
        self.assertFalse(hue_path("/apiary"))
        self.assertFalse(hue_path("/"))


class RefusalTests(unittest.TestCase):
    def test_a_v1_refusal_is_a_hue_error_list_without_the_key(self):
        body, status = refusal("/api/0123456789abcdef/lights/1/state", "PUT")
        self.assertEqual(status, 200)
        self.assertEqual(body, [{"error": {
            "type": 4, "address": "/lights/1/state",
            "description": "method, PUT, not available for resource, /lights/1/state"}}])

    def test_the_bare_v1_root_gets_a_v1_refusal(self):
        body, status = refusal("/api", "PATCH")
        self.assertEqual(status, 200)
        self.assertEqual(body[0]["error"]["type"], 4)

    def test_a_v2_refusal_is_405_with_hue_errors(self):
        body, status = refusal("/clip/v2/resource/scene/abc", "DELETE")
        self.assertEqual(status, 405)
        self.assertEqual(body, {"data": [], "errors": [
            {"description": "method, DELETE, not available for resource, "
                            "/clip/v2/resource/scene/abc"}]})


if __name__ == "__main__":
    unittest.main()
