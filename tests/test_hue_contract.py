"""The declared virtual Hue contract matches the code and the pinned runtime."""

import ast
import inspect
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bridge"))

from hue_contract import CONTRACT  # noqa: E402
from hue_refusals import Refusals  # noqa: E402

from lights_can_communicate_v2_core import config  # noqa: E402
from lights_can_communicate_v2_core.services import GATEWAY_MODULES  # noqa: E402

UPSTREAM = Path("/opt/hue-emulator/HueEmulator3.py")

# Runs the real bootstrap without serving and prints the Flask URL map.
_ROUTES_DRIVER = r'''
import ast
import json
import os
import sys
from pathlib import Path

directory, source = sys.argv[1:]
os.environ.update(CONFIG_PATH=directory, IP="127.0.0.1", MAC="00:17:88:00:fa:01",
                  DEBUG="false", PROBE_HUE_STRIP="true", PROBE_HUE_PLAY="true",
                  PROBE_ENTERTAINMENT="true", PROBE_GOVEE_GRADIENT="true",
                  PROBE_LIVE_OUTPUT="false", PROBE_ADAPTER_URL="http://127.0.0.1:19880")
(Path(directory) / "live-output-hold").touch()
sys.path.insert(0, str(Path(source).parent))
sys.argv = [source, "--docker"]


{SERVED}

def dump_routes(namespace):
    rows = sorted({(rule.rule, served(rule)) for rule in namespace["app"].url_map.iter_rules()})
    with open(Path(directory) / "routes.json", "w") as stream:
        json.dump([[rule, list(methods)] for rule, methods in rows], stream)


class ReplaceMain(ast.NodeTransformer):
    def visit_Call(self, node):
        if isinstance(node.func, ast.Name) and node.func.id == "main" and not node.args:
            call = ast.Call(func=ast.Name(id="__dump_routes", ctx=ast.Load()),
                            args=[ast.Call(func=ast.Name(id="globals", ctx=ast.Load()),
                                           args=[], keywords=[])], keywords=[])
            return ast.copy_location(call, node)
        return self.generic_visit(node)


tree = ast.fix_missing_locations(ReplaceMain().visit(ast.parse(Path(source).read_text())))
namespace = {"__name__": "__main__", "__file__": source, "__dump_routes": dump_routes}
exec(compile(tree, source, "exec"), namespace)
os._exit(0)
'''


def served(rule):
    """The methods a view registers: Flask adds OPTIONS to every rule and Werkzeug
    adds HEAD to every GET rule, so those two count only when a view asks for them."""
    methods = set(rule.methods)
    if getattr(rule, "provide_automatic_options", False):
        methods.discard("OPTIONS")
    if "GET" in methods:
        methods.discard("HEAD")
    return tuple(sorted(methods))


ROUTES_DRIVER = _ROUTES_DRIVER.replace("{SERVED}", inspect.getsource(served))
WRITES = {"PUT", "POST", "DELETE", "PATCH"}


def served_routes():
    source = ROOT / "bridge/bootstrap.py"
    with tempfile.TemporaryDirectory(prefix="tmp_routes-") as directory:
        driver = Path(directory) / "tmp_routes_driver.py"
        driver.write_text(ROUTES_DRIVER)
        process = subprocess.run(
            [sys.executable, "-B", str(driver), directory, str(source)],
            capture_output=True, text=True, timeout=60, cwd=directory,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        if process.returncode != 0:
            raise AssertionError(process.stderr[-2500:])
        rows = json.loads((Path(directory) / "routes.json").read_text())
    return {(rule, method) for rule, methods in rows for method in methods}


class ContractTests(unittest.TestCase):
    def test_contract_is_plain_json(self):
        self.assertEqual(json.loads(json.dumps(CONTRACT)), CONTRACT)
        self.assertEqual(CONTRACT["version"], 1)

    def test_one_image_digest(self):
        image = CONTRACT["runtime"]["image"]
        self.assertRegex(image, r"^diyhue/core@sha256:[0-9a-f]{64}$")
        dockerfile = re.search(r"^ARG BASE=(\S+)$", (ROOT / "Dockerfile").read_text(), re.M)
        compose = re.search(r"^\s*image:\s*(\S+)$", (ROOT / "bridge/compose.yaml").read_text(),
                            re.M)
        # Evidence files are a record of the image they were taken with; they stay as they are.
        self.assertEqual(dockerfile.group(1), image)
        self.assertEqual(config.GATEWAY_IMAGE, image)
        self.assertEqual(compose.group(1), image)

    def test_declared_metadata_matches_bootstrap(self):
        source = (ROOT / "bridge/bootstrap.py").read_text()
        declared = CONTRACT["declared"]
        for key in ("apiversion", "swversion"):
            with self.subTest(key=key):
                self.assertIn(f'"{key}": "{declared[key]}"', source)
        # diyHue's own model id; the live pairing evidence records it.
        evidence = json.loads((ROOT / "bridge/evidence/observations.json").read_text())
        self.assertEqual(declared["modelid"], evidence["bridge_model"])

    def test_every_patch_point_names_a_reason(self):
        self.assertTrue(CONTRACT["patch_points"])
        seen = set()
        for point in CONTRACT["patch_points"]:
            with self.subTest(point=point["name"]):
                self.assertIn(point["kind"], ("function", "method", "binding"))
                self.assertTrue(point["why"].strip())
                self.assertEqual(point["params"] is None, point["kind"] == "binding")
                self.assertNotIn((point["file"], point["name"]), seen)
                seen.add((point["file"], point["name"]))

    def test_patch_points_cover_every_name_the_bridge_relies_on(self):
        named = {(point["file"], point["name"]) for point in CONTRACT["patch_points"]}
        required = {
            ("services/entertainment.py", "_psk_value"),
            ("HueObjects/Group.py", "Group.getV2Room"),
            ("HueObjects/Group.py", "Group.getV2Zone"),
            ("HueObjects/Group.py", "Group.add_light"),
            ("HueObjects/EntertainmentConfiguration.py", "EntertainmentConfiguration.add_light"),
            ("HueObjects/ApiUser.py", "ApiUser.__init__"),
            ("configManager/__init__.py", "runtimeConfig"),
            ("configManager/__init__.py", "bridgeConfig"),
            ("HueEmulator3.py", "signal"),
            ("services/eventStreamer.py", "stream"),
            # The identity snapshot (hue_identity) saves and rebuilds through these.
            ("HueObjects/ApiUser.py", "ApiUser.save"),
            ("HueObjects/Scene.py", "Scene.__init__"),
            ("HueObjects/Scene.py", "Scene.save"),
            ("HueObjects/Group.py", "Group.__init__"),
            ("configManager/configHandler.py", "Config.CONFIG_FILES"),
            # Pairing names are chosen through it, never a removed one (hue_identity).
            ("flaskUI/restful.py", "uuid"),
            # No update check or install leaves the LAN (bootstrap keep_bundled_runtime).
            *{(file, name) for file in ("services/updateManager.py", "flaskUI/restful.py")
              for name in ("versionCheck", "githubCheck", "githubInstall")},
        }
        self.assertEqual(sorted(required - named), [])
        # Physical output stays refused only while every protocol keeps set_light.
        protocols = {name for file, name in named if file.startswith("lights/protocols/")
                     and file != "lights/protocols/__init__.py"}
        self.assertEqual(protocols, {"set_light"})
        files = {file for file, name in named if name == "set_light"}
        self.assertEqual(len(files), 22)

    def test_supported_routes_have_evidence(self):
        supported = [route for route in CONTRACT["routes"] if route["supported"]]
        self.assertTrue(supported)
        for route in supported:
            with self.subTest(rule=route["rule"]):
                self.assertTrue((ROOT / route["evidence"]).is_file(), route["evidence"])
        seen = set()
        for route in CONTRACT["routes"]:
            with self.subTest(rule=route["rule"], method=route["method"]):
                self.assertIn(route["owner"], ("diyhue", "project"))
                self.assertIn(route["method"],
                              ("GET", "HEAD", "OPTIONS", "PUT", "POST", "DELETE", "PATCH"))
                self.assertEqual(route["write"], route["method"] in WRITES)
                self.assertNotIn((route["rule"], route["method"]), seen)
                seen.add((route["rule"], route["method"]))

    def test_supported_requests_narrow_a_served_unsupported_route(self):
        routes = {(route["rule"], route["method"]): route for route in CONTRACT["routes"]}
        readme = (ROOT / "bridge/README.md").read_text()
        self.assertTrue(CONTRACT["supported_requests"])
        for item in CONTRACT["supported_requests"]:
            with self.subTest(rule=item["rule"], method=item["method"]):
                route = routes[(item["rule"], item["method"])]
                self.assertFalse(route["supported"])
                self.assertTrue(item["view_args"])
                self.assertTrue((ROOT / item["evidence"]).is_file(), item["evidence"])
                self.assertIn(f"| {item['method']} | `{item['path']}` |", readme)

    def test_only_framework_methods_are_left_out(self):
        class Rule:
            def __init__(self, methods, automatic):
                self.methods, self.provide_automatic_options = set(methods), automatic

        self.assertEqual(served(Rule({"GET", "HEAD", "OPTIONS"}, True)), ("GET",))
        # A view that registers OPTIONS itself, or HEAD without GET, keeps them.
        self.assertEqual(served(Rule({"GET", "HEAD", "OPTIONS"}, False)), ("GET", "OPTIONS"))
        self.assertEqual(served(Rule({"HEAD", "OPTIONS"}, True)), ("HEAD",))

    def test_readme_lists_supported_routes(self):
        readme = (ROOT / "bridge/README.md").read_text()
        for route in CONTRACT["routes"]:
            if route["supported"]:
                with self.subTest(rule=route["rule"], method=route["method"]):
                    row = f"| {route['method']} | `{route['rule']}` |"
                    self.assertTrue(row in readme, row)

    def test_gateway_ships_the_contract(self):
        self.assertIn("hue_contract", GATEWAY_MODULES)

    def test_gateway_ships_every_bridge_module_the_bootstrap_imports(self):
        bridge = ROOT / "bridge"
        tree = ast.parse((bridge / "bootstrap.py").read_text())
        imported = {alias.name.split(".")[0] for node in ast.walk(tree)
                    if isinstance(node, ast.Import) for alias in node.names}
        imported |= {node.module.split(".")[0] for node in ast.walk(tree)
                     if isinstance(node, ast.ImportFrom) and node.module}
        local = sorted(name for name in imported if (bridge / f"{name}.py").exists())
        self.assertIn("hue_identity", local)
        compose = (bridge / "compose.yaml").read_text()
        for name in local:
            with self.subTest(module=name):
                self.assertIn(name, GATEWAY_MODULES)
                self.assertIn(f"./{name}.py:/probe/{name}.py:ro", compose)


@unittest.skipUnless(UPSTREAM.exists(), "Requires the pinned public diyHue image")
class CapturedClientTests(unittest.TestCase):
    def test_every_captured_client_request_is_supported(self):
        # The owner capture session shows what the Hue app and the Sync Box send; each
        # of those requests is in the contract, so enforcement never refuses them.
        from werkzeug.routing import Map, Rule

        urls = Map([Rule(route["rule"], methods=[route["method"]], endpoint=route["rule"])
                    for route in CONTRACT["routes"]]).bind("bridge")
        refusals = Refusals(CONTRACT)
        captured = {}
        for path in sorted((ROOT / "tests/golden/hue").glob("*.json")):
            data = json.loads(path.read_text())
            if data["source"] == "capture":
                captured[path.stem] = data
        self.assertEqual(set(captured), {"hue-app-session", "sync-box-session"})
        for flow, data in captured.items():
            for step in data["steps"]:
                if "request" not in step or step.get("setup"):
                    continue
                sent = step["request"]
                with self.subTest(flow=flow, method=sent["method"], path=sent["path"]):
                    # A placeholder stands for one path segment of this bridge.
                    path = re.sub(r"<[^<>]*>", "X", sent["path"])
                    rule, _ = urls.match(path, method=sent["method"])
                    self.assertTrue(refusals.supported(rule, sent["method"], {}), rule)


@unittest.skipUnless(UPSTREAM.exists(), "Requires the pinned public diyHue image")
class PinnedRuntimeContractTests(unittest.TestCase):
    def test_python_version_matches(self):
        self.assertEqual(platform.python_version(), CONTRACT["runtime"]["python"])

    def test_routes_match_url_map(self):
        declared = {(route["rule"], route["method"]) for route in CONTRACT["routes"]}
        served = served_routes()
        self.assertEqual(sorted(served - declared), [], "served but not in the contract")
        self.assertEqual(sorted(declared - served), [], "in the contract but not served")


if __name__ == "__main__":
    unittest.main()
