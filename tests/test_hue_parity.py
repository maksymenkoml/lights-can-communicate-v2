"""Recorded Hue client exchanges still get the same answers (pinned diyHue image only).

Each fixture in ``tests/golden/hue`` is one flow: its requests, the normalized
responses and the bridge state they lead to (see ``bridge/hue_parity.py``). A flow
runs in a fresh bootstrap; a difference fails with the flow and the first differing
field. ``HUE_PARITY_UPDATE=1`` with a writable checkout rewrites the expected side
from the current runtime, for a new flow or a deliberate change.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests/golden/hue"
REPLAY = ROOT / "tests/hue_parity_replay.py"


def first_difference(expected, actual, path="$"):
    """The path and both values of the first difference, or None."""
    if type(expected) is not type(actual):
        return path, expected, actual
    if isinstance(expected, dict):
        for key in sorted(set(expected) | set(actual)):
            if key not in expected or key not in actual:
                return f"{path}.{key}", expected.get(key, "<absent>"), actual.get(key, "<absent>")
            found = first_difference(expected[key], actual[key], f"{path}.{key}")
            if found:
                return found
        return None
    if isinstance(expected, list):
        for index, (left, right) in enumerate(zip(expected, actual)):
            found = first_difference(left, right, f"{path}[{index}]")
            if found:
                return found
        if len(expected) != len(actual):
            return f"{path}.length", len(expected), len(actual)
        return None
    return None if expected == actual else (path, expected, actual)


def replay(fixture):
    with tempfile.TemporaryDirectory(prefix="tmp_parity-") as directory:
        state = Path(directory) / "state"
        state.mkdir()
        result = Path(directory) / "result.json"
        process = subprocess.run(
            [sys.executable, "-B", str(REPLAY), str(state), str(ROOT / "bridge/bootstrap.py"),
             str(fixture), str(result)],
            capture_output=True, text=True, timeout=120, cwd=state,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        if process.returncode != 0:
            raise AssertionError(f"{fixture.name}: replay failed\n{process.stderr[-2500:]}")
        return json.loads(result.read_text())


class FixtureFormatTests(unittest.TestCase):
    def test_every_fixture_is_a_complete_flow(self):
        fixtures = sorted(GOLDEN.glob("*.json"))
        self.assertTrue(fixtures)
        for fixture in fixtures:
            with self.subTest(fixture=fixture.name):
                data = json.loads(fixture.read_text())
                self.assertEqual(data["flow"], fixture.stem)
                self.assertIn(data["source"], ("synthetic", "capture"))
                self.assertIn("state", data)
                for step in data["steps"]:
                    self.assertTrue("mark" in step or {"request", "response"} <= set(step))

    def test_fixtures_hold_no_keys_or_lan_details(self):
        sys.path.insert(0, str(ROOT / "bridge"))
        import hue_parity
        for fixture in sorted(GOLDEN.glob("*.json")):
            text = fixture.read_text()
            with self.subTest(fixture=fixture.name):
                for pattern in (hue_parity._KEY, hue_parity._IP, hue_parity._MAC):
                    self.assertIsNone(pattern.search(text), pattern.pattern)
                self.assertNotIn("001788FFFE", text.upper())


@unittest.skipUnless(Path("/opt/hue-emulator/HueEmulator3.py").exists(),
                     "Requires the pinned public diyHue image")
class ParityReplayTests(unittest.TestCase):
    def test_recorded_flows_get_the_same_answers(self):
        update = os.environ.get("HUE_PARITY_UPDATE") == "1"
        for fixture in sorted(GOLDEN.glob("*.json")):
            with self.subTest(flow=fixture.stem):
                data = json.loads(fixture.read_text())
                result = replay(fixture)
                if update:
                    data["steps"] = result["steps"]
                    data["state"] = result["state"]
                    fixture.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
                    continue
                expected = {"steps": data["steps"], "state": data["state"]}
                found = first_difference(expected, result)
                if found:
                    where, wanted, got = found
                    self.fail(f"{fixture.stem}: {where}: expected {json.dumps(wanted)[:300]}, "
                              f"got {json.dumps(got)[:300]}")


if __name__ == "__main__":
    unittest.main()
