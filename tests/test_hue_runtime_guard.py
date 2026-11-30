"""The start-up guard stops the gateway when diyHue no longer has what the bridge patches."""

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bridge"))

from hue_contract import CONTRACT  # noqa: E402
from hue_runtime_guard import GUARD_EXIT, STATUS_FILE, check, report  # noqa: E402

from lights_can_communicate_v2_core.services import GATEWAY_MODULES  # noqa: E402

UPSTREAM = Path("/opt/hue-emulator")

LIGHT = '''
from threading import Thread as Worker
handlers = []

class Light:
    def __init__(self, data):
        self.data = data

    def _setV1State(self, state, advertise=True):
        return state

    getV2Api = None


def StreamEvent(message):
    return message
'''


def point(name, kind="method", params=None, file="HueObjects/Light.py"):
    return {"file": file, "name": name, "kind": kind, "params": params, "why": "test"}


class GuardCheckTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="tmp_guard-")
        self.root = Path(self.directory.name)
        (self.root / "HueObjects").mkdir()
        (self.root / "HueObjects/Light.py").write_text(LIGHT)

    def tearDown(self):
        self.directory.cleanup()

    def test_matching_tree_passes(self):
        points = [point("Light.__init__", params=["self", "data"]),
                  point("Light._setV1State", params=["self", "state", "advertise"]),
                  point("StreamEvent", kind="function", params=["message"]),
                  point("Worker", kind="binding"),
                  point("handlers", kind="binding")]
        self.assertEqual(check(points, self.root), [])

    def test_missing_file(self):
        self.assertEqual(check([point("Scene.activate", file="HueObjects/Scene.py",
                                      params=["self", "data"])], self.root),
                         ["HueObjects/Scene.py:Scene.activate: missing"])

    def test_missing_class(self):
        self.assertEqual(check([point("Group.__init__", params=["self", "data"])], self.root),
                         ["HueObjects/Light.py:Group.__init__: missing"])

    def test_missing_method(self):
        self.assertEqual(check([point("Light.dynamicScenePlay",
                                      params=["self", "palette", "index"])], self.root),
                         ["HueObjects/Light.py:Light.dynamicScenePlay: missing"])

    def test_changed_parameters(self):
        self.assertEqual(check([point("Light._setV1State", params=["self", "state"])],
                               self.root),
                         ["HueObjects/Light.py:Light._setV1State: parameters changed"])

    def test_assignment_is_not_callable(self):
        self.assertEqual(check([point("Light.getV2Api", params=["self"])], self.root),
                         ["HueObjects/Light.py:Light.getV2Api: not callable"])

    def test_variadic_parameters_are_named(self):
        source = "def f(a, *rest, key=1, **more):\n    pass\n"
        (self.root / "HueObjects/Light.py").write_text(source)
        self.assertEqual(check([point("f", kind="function",
                                      params=["a", "*rest", "key", "**more"])], self.root), [])

    def test_keyword_only_parameters_are_a_change(self):
        source = ("class Light:\n"
                  "    def _setV1State(self, state, *, advertise=True):\n        pass\n")
        (self.root / "HueObjects/Light.py").write_text(source)
        expected = point("Light._setV1State", params=["self", "state", "advertise"])
        self.assertEqual(check([expected], self.root),
                         ["HueObjects/Light.py:Light._setV1State: parameters changed"])

    def test_positional_only_parameters_are_a_change(self):
        source = "def save(self, backup, /, resource=None):\n    pass\n"
        (self.root / "HueObjects/Light.py").write_text(source)
        self.assertEqual(check([point("save", kind="function",
                                      params=["self", "backup", "resource"])], self.root),
                         ["HueObjects/Light.py:save: parameters changed"])

    def test_a_declared_source_encoding_is_honored(self):
        source = "# -*- coding: latin-1 -*-\n# caf\xe9\ndef f():\n    pass\n"
        (self.root / "HueObjects/Light.py").write_bytes(source.encode("latin-1"))
        self.assertEqual(check([point("f", kind="function", params=[])], self.root), [])

    def test_a_function_that_became_async_is_a_change(self):
        source = "class Light:\n    async def getV2Api(self):\n        pass\n"
        (self.root / "HueObjects/Light.py").write_text(source)
        self.assertEqual(check([point("Light.getV2Api", params=["self"])], self.root),
                         ["HueObjects/Light.py:Light.getV2Api: now async"])

    def test_a_bare_annotation_binds_nothing(self):
        (self.root / "HueObjects/Light.py").write_text("app: object\n")
        self.assertEqual(check([point("app", kind="binding")], self.root),
                         ["HueObjects/Light.py:app: missing"])
        (self.root / "HueObjects/Light.py").write_text("app = object()\napp: object\n")
        self.assertEqual(check([point("app", kind="binding")], self.root), [])

    def test_unparsable_file_is_a_problem(self):
        (self.root / "HueObjects/Light.py").write_text("def broken(:\n")
        self.assertEqual(check([point("broken", kind="function", params=[])], self.root),
                         ["HueObjects/Light.py:broken: unreadable"])


class GuardReportTests(unittest.TestCase):
    def test_problems_are_written_and_a_pass_clears_them(self):
        with tempfile.TemporaryDirectory(prefix="tmp_guard-state-") as directory:
            state = Path(directory)
            report(state, ["HueObjects/Light.py:Light._setV1State: missing"])
            data = json.loads((state / STATUS_FILE).read_text())
            self.assertEqual(data, {"version": 1, "state": "incompatible",
                                    "problems": ["HueObjects/Light.py:Light._setV1State: missing"]})
            self.assertEqual((state / STATUS_FILE).stat().st_mode & 0o777, 0o644)
            report(state, [])
            self.assertFalse((state / STATUS_FILE).exists())
            report(state, [])

    def test_a_planted_temporary_link_is_not_followed(self):
        with tempfile.TemporaryDirectory(prefix="tmp_guard-state-") as directory:
            state = Path(directory)
            victim = state / "victim.txt"
            victim.write_text("keep\n")
            (state / (STATUS_FILE + ".tmp")).symlink_to(victim)
            report(state, ["HueObjects/Light.py:Light._setV1State: missing"])
            self.assertEqual(victim.read_text(), "keep\n")
            self.assertEqual(json.loads((state / STATUS_FILE).read_text())["state"],
                             "incompatible")
            self.assertEqual(sorted(p.name for p in state.iterdir()),
                             sorted([STATUS_FILE, STATUS_FILE + ".tmp", "victim.txt"]))

    def test_an_unwritable_state_folder_does_not_raise(self):
        missing = Path(tempfile.gettempdir()) / "tmp_guard-missing" / "state"
        report(missing, ["HueObjects/Light.py:Light._setV1State: missing"])
        report(missing, [])

    def test_no_state_folder_writes_nothing(self):
        report(None, ["HueObjects/Light.py:Light._setV1State: missing"])

    def test_gateway_ships_the_guard(self):
        self.assertIn("hue_runtime_guard", GATEWAY_MODULES)
        self.assertEqual(GUARD_EXIT, 78)


# Runs the real bootstrap with one extra patch point that the pinned tree lacks.
STOP_DRIVER = textwrap.dedent(r'''
    import copy
    import json
    import os
    import sys
    import types
    from pathlib import Path

    directory, source = sys.argv[1:]
    os.environ.update(CONFIG_PATH=directory, IP="127.0.0.1", MAC="00:17:88:00:fa:01",
                      PROBE_ADAPTER_URL="http://127.0.0.1:19880")
    sys.path.insert(0, str(Path(source).parent))
    import hue_contract
    changed = copy.deepcopy(hue_contract.CONTRACT)
    changed["patch_points"].append({"file": "HueObjects/Light.py", "name": "Light.vanished",
                                    "kind": "method", "params": ["self"], "why": "test"})
    hue_contract.CONTRACT = changed
    sys.argv = [source, "--docker"]
    code = None
    try:
        exec(compile(Path(source).read_text(), source, "exec"), {"__name__": "__main__"})
    except SystemExit as stop:
        code = stop.code
    loaded = sorted(name for name in ("HueObjects", "configManager", "HueEmulator3")
                    if name in sys.modules)
    print(json.dumps({"code": code, "loaded": loaded}), flush=True)
    os._exit(0)
''')


@unittest.skipUnless((UPSTREAM / "HueEmulator3.py").exists(),
                     "Requires the pinned public diyHue image")
class PinnedGuardTests(unittest.TestCase):
    def test_pinned_tree_passes(self):
        self.assertEqual(check(CONTRACT["patch_points"], UPSTREAM), [])

    def test_bootstrap_stops_on_a_changed_runtime(self):
        source = ROOT / "bridge/bootstrap.py"
        with tempfile.TemporaryDirectory(prefix="tmp_guard-stop-") as directory:
            driver = Path(directory) / "tmp_stop_driver.py"
            driver.write_text(STOP_DRIVER)
            process = subprocess.run(
                [sys.executable, "-B", str(driver), directory, str(source)],
                capture_output=True, text=True, timeout=30, cwd=directory,
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
            self.assertEqual(process.returncode, 0, process.stderr[-2500:])
            result = json.loads(process.stdout.strip().splitlines()[-1])
            self.assertEqual(result, {"code": GUARD_EXIT, "loaded": []})
            self.assertIn("HueObjects/Light.py:Light.vanished: missing", process.stderr)
            data = json.loads((Path(directory) / STATUS_FILE).read_text())
            self.assertEqual(data["problems"], ["HueObjects/Light.py:Light.vanished: missing"])


if __name__ == "__main__":
    unittest.main()
