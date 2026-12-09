"""Zone geometry of one layout row on the front wall."""

import json
import math
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
from desk_layout import FLOOR_ANCHOR_CM, LAMP_TYPES, ROLES, minimum_anchor_height  # noqa: E402
from govee_models import MODELS  # noqa: E402
from light_geometry import (  # noqa: E402
    GEOMETRIES,
    geometry_for,
    sample_height,
    segment_spans,
    zone_points,
)

ROOT = Path(__file__).resolve().parents[1]

SCREEN = {"positionCm": {"x": 100, "height": 110}, "inches": math.hypot(80, 45) / 2.54}


def row(identifier, x=100, height=60, **fields):
    return {"id": identifier, "positionCm": {"x": x, "height": height}, **fields}


class LightGeometryTests(unittest.TestCase):
    def test_h6076_entry_holds_the_floor_lamp_constants(self):
        self.assertEqual(GEOMETRIES["H6076"], {
            "kind": "segmented-floor", "zones": 7, "anchor_offset_cm": 60,
            "first_cm": 6, "span_cm": 128,
        })

    def test_geometries_come_from_the_capability_table(self):
        self.assertEqual(GEOMETRIES, {model: entry["geometry"] for model, entry in MODELS.items()})

    def test_every_role_row_has_a_geometry(self):
        for identifier in ROLES:
            self.assertIn(geometry_for(row(identifier))["kind"],
                          {"segmented-floor", "screen", "point"})

    def test_geometry_for_roles_and_models(self):
        for identifier in ("govee-left", "govee-right"):
            self.assertEqual(geometry_for(row(identifier)), GEOMETRIES["H6076"])
        self.assertEqual(geometry_for(row("hue-monitor")), {"kind": "screen"})
        for identifier in ("play-left", "play-center", "play-right"):
            self.assertEqual(geometry_for(row(identifier)), {"kind": "point"})
        device = "device-" + "a" * 32
        self.assertEqual(geometry_for(row(device, model="H6076")), GEOMETRIES["H6076"])
        self.assertEqual(geometry_for(row(device, model="X1")), {"kind": "point"})
        self.assertEqual(geometry_for(row("virtual-spare", model="H6076")), GEOMETRIES["H6076"])
        self.assertEqual(geometry_for(row("virtual-spare")), {"kind": "point"})
        # A role row never takes its geometry from a model field.
        self.assertEqual(geometry_for(row("play-left", model="H6076")), {"kind": "point"})

    def test_zone_points_segmented_floor_matches_segment_centres(self):
        lamp = row("govee-left", x=20, height=60)
        points = zone_points(lamp, SCREEN)
        self.assertEqual(len(points), 7)
        for index, (x, height) in enumerate(points):
            self.assertEqual(x, 20)
            self.assertAlmostEqual(height, 6 + (index + .5) * 128 / 7)
        spans = segment_spans(lamp)
        self.assertEqual([(low + high) / 2 for low, high in spans], [h for _, h in points])
        self.assertEqual(spans[0][0], 6)
        self.assertAlmostEqual(spans[-1][1], 134)
        # The anchor is 60 cm above the base: raising the anchor raises every zone.
        raised = zone_points(row("govee-left", x=20, height=110), SCREEN)
        for (_, high), (_, low) in zip(raised, points):
            self.assertAlmostEqual(high - 50, low)

    def test_screen_zones_are_the_nine_anchors_of_the_monitor_strip(self):
        width = SCREEN["inches"] * 2.54 * 16 / math.hypot(16, 9)
        height = width * 9 / 16
        points = zone_points(row("hue-monitor", x=100, height=110), SCREEN)
        self.assertEqual(len(points), 9)
        self.assertAlmostEqual(points[0][0], 100 - width / 2)
        self.assertAlmostEqual(points[0][1], 110 - height / 2)
        self.assertAlmostEqual(points[4][0], 100)
        self.assertAlmostEqual(points[4][1], 110 + height / 2)
        self.assertAlmostEqual(points[8][0], 100 + width / 2)
        self.assertAlmostEqual(points[8][1], 110 - height / 2)
        # The screen position comes from the screen, not from the row.
        moved = zone_points(row("hue-monitor", x=0, height=0), SCREEN)
        self.assertEqual(moved, points)

    def test_point_lights_have_one_zone_at_their_position(self):
        self.assertEqual(zone_points(row("play-left", x=70, height=40), SCREEN), [(70, 40)])
        self.assertEqual(zone_points(row("device-" + "b" * 32, model="X1", x=5, height=15),
                                     SCREEN), [(5, 15)])
        self.assertEqual(segment_spans(row("play-left")), [])


    def test_a_table_lamp_is_sampled_at_its_shade_above_the_foot(self):
        table = row("device-" + "c" * 32, model="H6022", x=30, height=75)
        table["shape"] = "table"
        self.assertEqual(LAMP_TYPES["table"]["lens_cm"], 17)
        self.assertEqual(zone_points(table, SCREEN), [(30, 75 + 17)])

    def test_every_type_samples_at_its_lens(self):
        for shape, entry in LAMP_TYPES.items():
            with self.subTest(shape=shape):
                light = row("device-" + "d" * 32, model="X1", x=40, height=120, shape=shape)
                floor = entry["mount"] == "floor"
                # A floor-mount type's lens is measured from its base, 60 cm below the anchor.
                base = 120 - FLOOR_ANCHOR_CM if floor else 120
                self.assertEqual(sample_height(light), base + entry["lens_cm"])
                self.assertEqual(zone_points(light, SCREEN), [(40, base + entry["lens_cm"])])
                self.assertEqual(minimum_anchor_height(light, None),
                                 FLOOR_ANCHOR_CM if floor else
                                 0 if entry["mount"] == "surface" else 5)

    def test_a_floor_column_of_one_zone_is_one_light_at_its_lens(self):
        column = row("device-" + "e" * 32, model="LTX001", x=40, height=60, shape="floor")
        self.assertEqual(geometry_for(column), {"kind": "point"})
        self.assertEqual(segment_spans(column), [])
        self.assertEqual(zone_points(column, SCREEN), [(40, LAMP_TYPES["floor"]["lens_cm"])])
        # The H6076 keeps its seven segments as a floor column.
        h6076 = row("device-" + "e" * 32, model="H6076", x=40, height=60, shape="floor")
        self.assertEqual(len(zone_points(h6076, SCREEN)), 7)

    def test_an_h6076_given_another_type_samples_like_that_type(self):
        for shape in ("uplighter", "bar", "table"):
            with self.subTest(shape=shape):
                light = row("device-" + "e" * 32, model="H6076", x=40, height=60, shape=shape)
                self.assertEqual(geometry_for(light), {"kind": "point"})
                self.assertEqual(segment_spans(light), [])
                self.assertEqual(zone_points(light, SCREEN), [(40, sample_height(light))])
        self.assertEqual(zone_points(row("device-" + "e" * 32, model="H6076", height=60,
                                         shape="uplighter"), SCREEN), [(100, 120)])
        # The role lamps keep their segments whatever a row says.
        self.assertEqual(len(zone_points(row("govee-left", shape="bar"), SCREEN)), 7)

    @unittest.skipUnless(shutil.which("node"), "parity requires the local Node runtime")
    def test_light_studio_samples_every_type_where_the_bridge_does(self):
        rows = [row("device-" + "%032x" % index, model="X1", x=40 + index * 10, height=120,
                    shape=shape, zones=1)
                for index, shape in enumerate(LAMP_TYPES)]
        rows.append(row("device-" + "f" * 32, model="H6076", x=20, height=60, shape="floor",
                        zones=7))
        # An H6076 the owner gave another type samples like that type on both sides.
        rows += [row("device-" + "f" * 32, model="H6076", x=20, height=60, shape=shape,
                     zones=7) for shape in ("uplighter", "bar")]
        script = """
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const tests=fs.readFileSync('tests/setup_studio_client.test.cjs','utf8');
const source=tests.split('\\ntest(')[0];
const rows=JSON.parse(process.argv[1]);
// The heights Light Studio samples for one layout row, bottom to top.
const heights=`(row=>{
 const lamp=fromLayout({version:10,gridStepCm:5,room:'Office',furniture:[],
  devices:[{...row,name:'Lamp',scale:80,orientation:'horizontal'}]}).lamps[0];
 const count=segmentedFloor(lamp)?7:1;
 return JSON.stringify(Array.from({length:count},(_,i)=>zoneHeight(lamp,i)));
})`;
vm.runInNewContext(source+`
harness().then(app=>console.log(JSON.stringify({
 types:JSON.parse(app.run('JSON.stringify(TYPE_FALLBACK)')),
 heights:rows.map(row=>JSON.parse(app.run(heights+'('+JSON.stringify(row)+')')))})));`,
 {require,__dirname:path.join(process.cwd(),'tests'),structuredClone,AbortController,
  setImmediate,console,rows,heights});
"""
        result = subprocess.run(["node", "-e", script, json.dumps(rows)], cwd=ROOT,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        found = json.loads(result.stdout)
        self.assertEqual(found["types"], LAMP_TYPES, "the page's copy of the vocabulary")
        for light, heights in zip(rows, found["heights"]):
            with self.subTest(shape=light["shape"], model=light["model"]):
                expected = [height for _, height in zone_points(light, SCREEN)]
                self.assertEqual(len(heights), len(expected))
                for client, bridge in zip(heights, expected):
                    self.assertAlmostEqual(client, bridge)

if __name__ == "__main__":
    unittest.main()
