"""Owner names from Light Studio rename the virtual Hue lights, without vendor startup."""
import ast
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bridge"))
from hue_names import SLOT_ROLES, OwnerNames, project_default_names  # noqa: E402
from lamp_names import GOVEE_LIMIT, HUE_LIMIT, LampNames  # noqa: E402


def light(slot, name):
    return types.SimpleNamespace(id_v1=slot, id_v2="id-" + slot, name=name)


DEFAULTS = frozenset({"Govee Left", "Govee Right", "Hue Monitor", "Hue Play Center"})


class Fixture:
    def __init__(self, defaults=DEFAULTS):
        self.directory = tempfile.TemporaryDirectory()
        self.store = LampNames(Path(self.directory.name) / "lamp-names.json")
        self.lights = {"1": light("1", "Govee Left"), "2": light("2", "Govee Right"),
                       "3": light("3", "Hue Monitor")}
        self.saves = 0
        self.published = []
        self.owner = OwnerNames(
            self.lights, {"1": "left", "2": "right", "3": "strip"}, self.store,
            {"1": GOVEE_LIMIT, "2": GOVEE_LIMIT, "3": HUE_LIMIT}, defaults,
            save=self.save, publish=self.published.append)

    def save(self):
        self.saves += 1

    def name(self, role, name, source="studio"):
        self.store.set(role, name, source, GOVEE_LIMIT)


class StoreTestCase(unittest.TestCase):
    def fixture(self, **kwargs):
        fixture = Fixture(**kwargs)
        self.addCleanup(fixture.directory.cleanup)
        return fixture


class OwnerNamesTests(StoreTestCase):
    def test_without_a_store_name_nothing_is_renamed_saved_or_published(self):
        fixture = self.fixture()
        self.assertEqual(fixture.owner.apply(), [])
        self.assertEqual([lamp.name for lamp in fixture.lights.values()],
                         ["Govee Left", "Govee Right", "Hue Monitor"])
        self.assertEqual((fixture.saves, fixture.published), (0, []))
        self.assertEqual(fixture.store.names(), {})

    def test_start_applies_names_and_keeps_resource_identity(self):
        fixture = self.fixture()
        fixture.name("left", "Desk left")
        fixture.name("strip", "Monitor bar")
        fixture.name("hue_left", "No light")
        self.assertEqual(fixture.owner.apply(announce=False), ["1", "3"])
        self.assertEqual([lamp.name for lamp in fixture.lights.values()],
                         ["Desk left", "Govee Right", "Monitor bar"])
        self.assertEqual([lamp.id_v2 for lamp in fixture.lights.values()],
                         ["id-1", "id-2", "id-3"])
        self.assertEqual((fixture.saves, fixture.published), (1, []))

    def test_a_store_name_renames_the_virtual_light(self):
        fixture = self.fixture()
        fixture.name("left", "Desk left")
        fixture.owner.apply(announce=False)
        for _ in range(3):
            self.assertEqual(fixture.owner.apply(), [])
        self.assertEqual((fixture.saves, fixture.published), (1, []))
        fixture.name("right", "Desk right")
        self.assertEqual(fixture.owner.apply(), ["2"])
        self.assertEqual(fixture.published, [[fixture.lights["2"]]])
        self.assertEqual(fixture.saves, 2)
        fixture.name("left", "Floor lamp", "homekit")
        self.assertEqual(fixture.owner.apply(), ["1"])
        self.assertEqual(fixture.lights["1"].name, "Floor lamp")

    def test_a_hue_app_rename_on_the_virtual_bridge_is_a_store_change(self):
        fixture = self.fixture()
        fixture.name("left", "Desk")
        fixture.owner.apply(announce=False)
        fixture.lights["1"].name = "Desk lamp"
        self.assertEqual(fixture.owner.apply(), [])
        self.assertEqual(fixture.lights["1"].name, "Desk lamp")
        self.assertEqual(fixture.store.entry("left")["name"], "Desk lamp")
        self.assertEqual(fixture.store.entry("left")["source"], "virtual")
        self.assertEqual((fixture.saves, fixture.published), (1, []))
        self.assertEqual(fixture.owner.apply(), [])

    def test_the_name_owner_names_wrote_is_not_a_change(self):
        fixture = self.fixture()
        fixture.name("left", "Desk")
        fixture.owner.apply(announce=False)
        self.assertEqual(fixture.lights["1"].name, "Desk")
        before = fixture.store.entry("left")
        with mock.patch.object(fixture.store, "set") as store_set:
            self.assertEqual(fixture.owner.apply(), [])
            store_set.assert_not_called()
        self.assertEqual(fixture.store.entry("left"), before)
        self.assertEqual(before["source"], "studio")

    def test_a_long_govee_name_shows_cut_and_the_cut_is_not_a_change(self):
        fixture = self.fixture()
        long_name = "Living room floor lamp by the sofa and the window"[:40]
        self.assertEqual(len(long_name), 40)
        fixture.name("left", long_name)
        self.assertEqual(fixture.owner.apply(announce=False), ["1"])
        self.assertEqual(fixture.lights["1"].name, long_name[:32])
        self.assertEqual(fixture.owner.apply(), [])
        self.assertEqual(fixture.store.entry("left")["name"], long_name)
        self.assertEqual(fixture.owner.apply(), [])
        self.assertEqual(fixture.store.entry("left")["name"], long_name)

    def test_an_owner_name_on_the_virtual_bridge_seeds_an_empty_store(self):
        fixture = self.fixture()
        fixture.lights["3"].name = "Reading lamp"
        self.assertEqual(fixture.owner.apply(announce=False), [])
        self.assertEqual(fixture.store.entry("strip")["name"], "Reading lamp")
        self.assertEqual(fixture.store.entry("strip")["source"], "virtual")
        self.assertEqual(fixture.store.names(), {"strip": "Reading lamp"})
        self.assertEqual((fixture.saves, fixture.published), (0, []))

    def test_a_govee_owner_name_on_the_virtual_bridge_does_not_seed(self):
        fixture = self.fixture()
        fixture.lights["1"].name = "Reading lamp"
        self.assertEqual(fixture.owner.apply(announce=False), [])
        self.assertEqual(fixture.store.names(), {})
        self.assertEqual(fixture.lights["1"].name, "Reading lamp")
        self.assertEqual(fixture.owner.apply(), [])
        self.assertEqual(fixture.store.names(), {})
        # A later rename on the virtual bridge is still a change.
        fixture.lights["1"].name = "Desk"
        self.assertEqual(fixture.owner.apply(), [])
        self.assertEqual(fixture.store.entry("left")["name"], "Desk")
        self.assertEqual(fixture.store.entry("left")["source"], "virtual")

    def test_a_virtual_owner_name_replaces_a_physical_seed_on_first_apply(self):
        fixture = self.fixture()
        fixture.store.seed("strip", "Lightstrip 27", "hue", HUE_LIMIT)
        fixture.lights["3"].name = "Reading lamp"
        self.assertEqual(fixture.owner.apply(announce=False), [])
        entry = fixture.store.entry("strip")
        self.assertEqual((entry["name"], entry["source"]), ("Reading lamp", "virtual"))
        self.assertNotIn("seeded", entry)
        self.assertEqual(fixture.lights["3"].name, "Reading lamp")

    def test_a_default_virtual_name_keeps_a_physical_seed(self):
        fixture = self.fixture()
        fixture.store.seed("strip", "Lightstrip 27", "hue", HUE_LIMIT)
        self.assertEqual(fixture.owner.apply(announce=False), ["3"])
        self.assertEqual(fixture.lights["3"].name, "Lightstrip 27")
        self.assertEqual(fixture.store.entry("strip")["source"], "hue")

    def test_a_real_hue_change_is_not_replaced(self):
        fixture = self.fixture()
        fixture.store.set("strip", "Lightstrip 27", "hue", HUE_LIMIT)
        fixture.lights["3"].name = "Reading lamp"
        self.assertEqual(fixture.owner.apply(announce=False), ["3"])
        self.assertEqual(fixture.lights["3"].name, "Lightstrip 27")
        self.assertEqual(fixture.store.entry("strip")["source"], "hue")

    def test_a_studio_name_stored_after_the_first_read_is_not_replaced(self):
        fixture = self.fixture()
        fixture.store.seed("strip", "Lightstrip 27", "hue", HUE_LIMIT)
        fixture.lights["3"].name = "Reading lamp"
        other = LampNames(fixture.store.path)
        read = fixture.store.entry

        def entry_then_studio_rename(light):
            # Light Studio (another process) renames the lamp once OwnerNames has read it.
            result = read(light)
            if light == "strip":
                other.set("strip", "Desk strip", "studio", HUE_LIMIT)
            return result

        fixture.store.entry = entry_then_studio_rename
        self.assertEqual(fixture.owner.apply(announce=False), ["3"])
        del fixture.store.entry
        entry = fixture.store.entry("strip")
        self.assertEqual((entry["name"], entry["source"]), ("Desk strip", "studio"))
        self.assertEqual(fixture.lights["3"].name, "Desk strip")

    def test_an_empty_store_takes_the_virtual_name_like_a_missing_one(self):
        fixture = self.fixture()
        LampNames(fixture.store.path, seed=dict).ensure_seeded()
        self.assertTrue(fixture.store.path.exists())
        fixture.lights["1"].name = "Old Govee name"
        fixture.lights["3"].name = "Reading lamp"
        self.assertEqual(fixture.owner.apply(announce=False), [])
        self.assertEqual(fixture.store.names(), {"strip": "Reading lamp"})

    def test_a_default_name_does_not_seed(self):
        fixture = self.fixture()
        fixture.lights["3"].name = "Hue Play Center"
        fixture.owner.apply(announce=False)
        fixture.owner.apply()
        self.assertEqual(fixture.store.names(), {})

    def test_a_store_name_beats_a_different_name_on_the_virtual_bridge_at_start(self):
        fixture = self.fixture()
        fixture.name("left", "Desk")
        fixture.lights["1"].name = "Stale"
        self.assertEqual(fixture.owner.apply(announce=False), ["1"])
        self.assertEqual(fixture.lights["1"].name, "Desk")
        self.assertEqual(fixture.store.entry("left")["source"], "studio")

    def test_a_default_name_after_a_rename_is_a_change(self):
        fixture = self.fixture()
        fixture.name("left", "Desk")
        fixture.owner.apply(announce=False)
        fixture.lights["1"].name = "Govee Left"
        self.assertEqual(fixture.owner.apply(), [])
        self.assertEqual(fixture.store.entry("left")["name"], "Govee Left")

    def test_an_invalid_rename_on_the_virtual_bridge_is_put_back(self):
        fixture = self.fixture()
        fixture.name("left", "Desk")
        fixture.owner.apply(announce=False)
        fixture.lights["1"].name = "   "
        self.assertEqual(fixture.owner.apply(), ["1"])
        self.assertEqual(fixture.lights["1"].name, "Desk")
        self.assertEqual(fixture.store.entry("left")["name"], "Desk")

    def test_a_failed_store_write_is_retried_and_other_lights_still_apply(self):
        fixture = self.fixture()
        fixture.name("right", "Desk right")
        fixture.owner.apply(announce=False)
        fixture.lights["1"].name = "Reading lamp"
        fixture.lights["3"].name = "Monitor bar"
        real = fixture.store.set
        calls = []

        def flaky(light, *args):
            calls.append(light)
            if light == "left":
                raise OSError("disk")
            return real(light, *args)

        with mock.patch.object(fixture.store, "set", side_effect=flaky):
            self.assertEqual(fixture.owner.apply(), [])
        self.assertEqual(calls, ["left", "strip"])
        self.assertEqual(fixture.store.names(), {"right": "Desk right", "strip": "Monitor bar"})
        self.assertEqual(fixture.owner.apply(), [])
        self.assertEqual(fixture.store.entry("left")["name"], "Reading lamp")

    def test_a_failed_store_read_never_stops_the_other_lights(self):
        fixture = self.fixture()
        fixture.name("right", "Desk right")
        real = fixture.store.entry

        def entry(light):
            if light == "left":
                raise OSError("disk")
            return real(light)

        with mock.patch.object(fixture.store, "entry", side_effect=entry):
            self.assertEqual(fixture.owner.apply(announce=False), ["2"])

    def test_a_light_that_already_has_the_name_is_not_saved_or_published(self):
        fixture = self.fixture()
        fixture.name("right", "Govee Right")
        self.assertEqual(fixture.owner.apply(), [])
        self.assertEqual((fixture.saves, fixture.published), (0, []))

    def test_every_name_this_project_gave_a_virtual_light_is_a_default(self):
        names = project_default_names([{"light": "govee-left"}, {"light": "H600100AB",
                                                                  "model": "H6001"}])
        for name in ("Govee Left", "Govee Right", "Hue Monitor", "Hue Play Left",
                     "Hue Play Center", "Hue Play Right", "Govee Left TEST",
                     "Hue Monitor PROXY", "Hue Play Right PROXY", "Govee H6001 00AB"):
            self.assertIn(name, names)
        self.assertNotIn("Desk lamp", names)

    def test_slot_roles_match_the_bridge_output_mapping(self):
        source = (ROOT / "bridge/bridge_output.py").read_text()
        for slot, role in SLOT_ROLES.items():
            self.assertIn(f'"{slot}"', source)
            self.assertIn(f'"{role}"', source)
        from bridge_output import BridgeOutput

        output = BridgeOutput("http://127.0.0.1:1", "t", include_strip=True,
                              include_hue_play=True)
        self.assertEqual(output.slots, SLOT_ROLES)


class BootstrapAnnouncementTests(unittest.TestCase):
    def test_renamed_lights_are_announced_as_a_v2_update_with_their_metadata(self):
        source = ROOT / "bridge/bootstrap.py"
        tree = ast.parse(source.read_text())
        function = next(node for node in ast.walk(tree)
                        if isinstance(node, ast.FunctionDef) and node.name == "publish_light_names")
        events = []
        namespace = {"StreamEvent": events.append, "time": __import__("time"),
                     "uuid": __import__("uuid")}
        exec(compile(ast.Module(body=[function], type_ignores=[]), str(source), "exec"),
             namespace)
        lamp = types.SimpleNamespace(getV2Api=lambda: {
            "id": "id-1", "id_v1": "/lights/1", "type": "light", "on": {"on": True},
            "metadata": {"name": "Desk left", "archetype": "sultan_bulb"}})
        namespace["publish_light_names"]([lamp])
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["type"], "update")
        self.assertEqual(events[0]["data"], [{
            "id": "id-1", "id_v1": "/lights/1", "type": "light",
            "metadata": {"name": "Desk left", "archetype": "sultan_bulb"}}])

    def test_bootstrap_applies_names_at_start_and_watches_changes(self):
        text = (ROOT / "bridge/bootstrap.py").read_text()
        self.assertIn("owner_names.apply(announce=False)", text)
        self.assertIn("name='desk-names'", text)
        self.assertIn("LampNames(state / \"lamp-names.json\"", text)
        self.assertIn("lamp_names.ensure_seeded()", text)
        self.assertIn("layout_store.before_write = lamp_names.ensure_seeded", text)


if __name__ == "__main__":
    unittest.main()
