"""Hue clients keep their pairing and scenes when diyHue's files are lost (pinned image)."""

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

DRIVER = r'''
import ast
import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path

phase, directory, source = sys.argv[1:]
state = Path(directory)
os.environ.update(CONFIG_PATH=str(state), IP="127.0.0.1", MAC="00:17:88:00:fa:01",
                  DEBUG="false", PROBE_HUE_STRIP="true", PROBE_HUE_PLAY="true",
                  PROBE_ENTERTAINMENT="true", PROBE_GOVEE_GRADIENT="true",
                  PROBE_LIVE_OUTPUT="false", PROBE_ADAPTER_URL="http://127.0.0.1:19880")
sys.path.insert(0, str(Path(source).parent))
sys.argv = [source, "--docker"]

import bridge_output
class NoLiveOutput:
    def __init__(self, *args, **kwargs):
        raise AssertionError("Live output forbidden in bootstrap fixture")
bridge_output.BridgeOutput = NoLiveOutput

def facts(g):
    config = g["config"]
    return {
        "bridgeid": config["config"]["bridgeid"],
        # diyHue updates the last use date in memory on each request and persists it
        # only with a later save, so it is not part of the identity.
        "users": {name: {key: value for key, value in user.save().items()
                         if key != "last_use_date"}
                  for name, user in config["apiUsers"].items()},
        "scenes": {key: [scene.id_v2, scene.name, scene.owner.username]
                   for key, scene in config["scenes"].items()},
        "groups": {key: [group.id_v2, group.name] for key, group in config["groups"].items()
                   if key != "0"},
        "lights": {key: lamp.id_v2 for key, lamp in config["lights"].items()},
    }

def persist(g):
    # The scheduler's debounced save, as diyHue runs it.
    bridge = g["configManager"].bridgeConfig
    bridge._last_dirty_time = 0
    bridge.save_dirty_if_needed()

def fixture_request(g):
    config = g["config"]
    client = g["app"].test_client()
    probe = {"hue-application-key": g["api_key"]}
    if phase == "seed":
        config["config"]["linkbutton"]["lastlinkbuttonpushed"] = time.time()
        paired = client.post("/api/", json={"devicetype": "Hue#iPhone",
                                            "generateclientkey": True}).get_json()
        username = paired[0]["success"]["username"]
        persist(g)
        room = client.get("/clip/v2/resource/room", headers=probe).get_json()["data"][0]
        xy = {"x": .2, "y": .3}
        body = {"metadata": {"name": "Snapshot fixture"},
                "group": {"rid": room["id"], "rtype": "room"},
                "actions": [{"target": {"rid": config["lights"]["1"].id_v2, "rtype": "light"},
                             "action": {"on": {"on": True}, "color": {"xy": xy}}}],
                "palette": {"color": [{"color": {"xy": xy}}]}}
        response = client.post("/clip/v2/resource/scene", json=body,
                               headers={"hue-application-key": username})
        result = response.get_json()
        assert response.status_code == 200 and not result.get("errors"), result
    elif phase == "delete":
        scene = next(scene for scene in config["scenes"].values()
                     if scene.name == "Snapshot fixture")
        response = client.delete("/clip/v2/resource/scene/" + scene.id_v2, headers=probe)
        assert response.status_code == 200, response.get_json()
        user = next(name for name, user in config["apiUsers"].items()
                    if user.name == "Hue#iPhone")
        result = client.delete(f"/api/{g['api_key']}/config/whitelist/{user}").get_json()
        assert "success" in json.dumps(result), result
        persist(g)
    elif phase == "revoke-own":
        # A paired client removes the bridge's own user; diyHue saves the delete.
        app_user = next(name for name, user in config["apiUsers"].items()
                        if user.name == "Hue#iPhone")
        result = client.delete(f"/api/{app_user}/config/whitelist/{g['api_key']}").get_json()
        assert "success" in json.dumps(result), result
        persist(g)
    elif phase == "revoke-lost":
        # The user disappears while diyHue handles the delete (a concurrent removal);
        # diyHue fails, so the removal must not stay recorded.
        identity = g["hue_identity"]
        real = identity.revoke
        def revoke(state_folder, user):
            recorded = real(state_folder, user)
            config["apiUsers"].pop(user.username, None)
            return recorded
        identity.revoke = revoke
        user = next(name for name, user in config["apiUsers"].items()
                    if user.name == "Hue#iPhone")
        response = client.delete(f"/api/{g['api_key']}/config/whitelist/{user}")
        assert "success" not in json.dumps(response.get_json(silent=True)), response.data
    elif phase == "repair":
        # diyHue generates the name of a removed pairing again.
        import uuid
        reused = (state / "reuse-name").read_text()
        real_uuid1 = uuid.uuid1
        uuid.uuid1 = lambda *args: uuid.UUID(hex=reused)
        try:
            config["config"]["linkbutton"]["lastlinkbuttonpushed"] = time.time()
            paired = client.post("/api/", json={"devicetype": "Hue#iPhone"}).get_json()
        finally:
            uuid.uuid1 = real_uuid1
        (state / "response-repair.json").write_text(json.dumps(paired))
        persist(g)
    elif phase == "pair-unreadable":
        (state / "hue-revoked.json").write_text("not json")
        config["config"]["linkbutton"]["lastlinkbuttonpushed"] = time.time()
        response = client.post("/api/", json={"devicetype": "Hue#iPad"})
        (state / "response-pair-unreadable.json").write_text(json.dumps(
            {"status": response.status_code, "body": response.get_json()}))
    elif phase == "revoke-indeterminate":
        # The record may or may not hold the removal on disk: the delete is refused
        # and the gateway restarts, so the start applies what the disk holds.
        restarts = []
        g["restart_gateway"] = lambda: restarts.append(True)
        g["hue_identity"].revoke = lambda state_folder, user: None
        user = next(name for name, user in config["apiUsers"].items()
                    if user.name == "Hue#iPhone")
        # The request log on the same disk fails too: Flask answers with an error
        # response instead, and the restart still follows it.
        log = state / "requests.jsonl"
        if log.exists():
            log.rename(state / "requests.jsonl.kept")
        log.mkdir()
        response = client.delete(f"/api/{g['api_key']}/config/whitelist/{user}")
        # The restart waits until the server has sent the answer and closes it.
        before_close = len(restarts)
        response.close()
        (state / "response-revoke-indeterminate.json").write_text(json.dumps(
            {"status": response.status_code, "before_close": before_close,
             "restarts": len(restarts)}))
    elif phase == "pair-chunked":
        # A chunked body without Content-Length whose first 64 KiB are a valid pairing.
        import io
        config["config"]["linkbutton"]["lastlinkbuttonpushed"] = time.time()
        valid = json.dumps({"devicetype": "Hue#Chunked"}).encode()
        body = valid + b" " * (64 * 1024 - len(valid)) + b"garbage"
        response = client.open("/api/", method="POST", input_stream=io.BytesIO(body),
                               content_type="application/json",
                               # The test client computes a length; a chunked
                               # request has none.
                               environ_overrides={"wsgi.input_terminated": True,
                                                  "CONTENT_LENGTH": ""})
        (state / "pair-chunked.json").write_text(json.dumps(
            {"status": response.status_code, "body": response.get_json(silent=True),
             "users": sorted(user.name for user in config["apiUsers"].values())}))
    elif phase == "pair-lock":
        # A slow pairing body is read before the shared lock, and the lock is free
        # again before the request is logged.
        seen = []
        log = state / "requests.jsonl"
        class Watched:
            def __init__(self):
                self.lock = threading.Lock()
            def acquire(self, *args):
                from flask import request
                body = getattr(request._get_current_object(), "_cached_data", None)
                seen.append(("acquire", body is not None))
                return self.lock.acquire(*args)
            def release(self):
                seen.append(("release", len(log.read_text().splitlines())
                             if log.exists() else 0))
                self.lock.release()
        g["revocation_lock"] = Watched()
        before = len(log.read_text().splitlines()) if log.exists() else 0
        client.post("/api/", json={"devicetype": "Hue#iPad"})
        # A pairing body over the limit is refused without the lock; a removal does
        # not read its body at all.
        large = client.post("/api/", data=b"{" + b" " * (70 * 1024) + b"}",
                            content_type="application/json")
        user = next(name for name, user in config["apiUsers"].items()
                    if user.name == "Hue#iPhone")
        client.delete(f"/api/{g['api_key']}/config/whitelist/{user}",
                      data=b"x" * (70 * 1024), content_type="application/octet-stream")
        (state / "pair-lock.json").write_text(json.dumps(
            {"before": before, "seen": seen, "large": [large.status_code, large.get_json()],
             "users": sorted(user.name for user in config["apiUsers"].values())}))
    elif phase in ("revoke", "revoke-refused"):
        if phase == "revoke-refused":
            def unwritable(*args, **kwargs):
                raise OSError(28, "No space left on device")
            g["hue_identity"]._replace = unwritable
        # The owner removes the app's pairing; the bridge stops before diyHue's
        # debounced save, so config.yaml and the snapshot still hold the key.
        user = next(name for name, user in config["apiUsers"].items()
                    if user.name == "Hue#iPhone")
        response = client.delete(f"/api/{g['api_key']}/config/whitelist/{user}")
        (state / f"response-{phase}.json").write_text(json.dumps(
            {"status": response.status_code, "body": response.get_json()}))
    (state / f"facts-{phase}.json").write_text(json.dumps(facts(g)))

def fixture_main(g):
    failures = []
    def request():
        try:
            fixture_request(g)
        except BaseException as error:
            failures.append(error)
    thread = threading.Thread(target=request, daemon=True)
    thread.start()
    thread.join(timeout=20)
    assert not thread.is_alive(), "Fixture request did not finish"
    if failures:
        raise failures[0]

class ReplaceMain(ast.NodeTransformer):
    count = 0
    def visit_Call(self, node):
        if isinstance(node.func, ast.Name) and node.func.id == "main" and not node.args:
            self.count += 1
            globals_call = ast.Call(func=ast.Name(id="globals", ctx=ast.Load()),
                                    args=[], keywords=[])
            fixture_call = ast.Call(func=ast.Name(id="__fixture_main", ctx=ast.Load()),
                                    args=[globals_call], keywords=[])
            return ast.copy_location(fixture_call, node)
        return self.generic_visit(node)

tree = ast.parse(Path(source).read_text(), filename=source)
replace = ReplaceMain()
tree = ast.fix_missing_locations(replace.visit(tree))
assert replace.count == 1
namespace = {"__name__": "__main__", "__file__": source, "__fixture_main": fixture_main}
try:
    exec(compile(tree, source, "exec"), namespace)
except SystemExit as error:
    # The bootstrap's own stop (the runtime guard's status) keeps its exit status.
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(error.code if isinstance(error.code, int) else 1)
except BaseException:
    traceback.print_exc()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(1)
os._exit(0)
'''


@unittest.skipUnless(Path("/opt/hue-emulator/HueEmulator3.py").exists(),
                     "Requires the pinned public diyHue image")
class IdentitySnapshotBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="tmp_identity-bootstrap-")
        self.addCleanup(self.folder.cleanup)
        self.state = Path(self.folder.name) / "state"
        self.state.mkdir()
        self.driver = Path(self.folder.name) / "tmp_identity_driver.py"
        self.driver.write_text(DRIVER)

    def run_phase(self, phase):
        source = Path(__file__).resolve().parents[1] / "bridge/bootstrap.py"
        return subprocess.run(
            [sys.executable, "-B", str(self.driver), phase, str(self.state), str(source)],
            capture_output=True, text=True, timeout=60, cwd=self.state,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})

    def start(self, phase):
        process = self.run_phase(phase)
        self.assertEqual(process.returncode, 0, process.stderr[-2500:])
        return json.loads((self.state / f"facts-{phase}.json").read_text())

    def lose_diyhue_files(self):
        removed = [path.name for path in self.state.glob("*.yaml")]
        for name in removed:
            (self.state / name).unlink()
        self.assertIn("config.yaml", removed)
        self.assertIn("scenes.yaml", removed)

    def test_one_lost_file_keeps_every_user_scene_and_id(self):
        # diyHue's loader drops a scene whose owner or group it cannot find, so a
        # lost users or groups file alone would lose the scenes as well.
        for name in ("config.yaml", "groups.yaml", "scenes.yaml", "lights.yaml"):
            with self.subTest(lost=name):
                self.state = Path(tempfile.mkdtemp(prefix="state-", dir=self.folder.name))
                seeded = self.start("seed")
                (self.state / name).unlink()
                self.assertEqual(self.start("restored"), seeded)
                self.assertEqual(self.start("again"), seeded)

    def app_user(self, facts):
        return next(name for name, user in facts["users"].items() if user["name"] == "Hue#iPhone")

    def test_an_acknowledged_revocation_holds_after_a_stop_before_the_save(self):
        for lost in (None, "config.yaml"):
            with self.subTest(lost=lost):
                self.state = Path(tempfile.mkdtemp(prefix="state-", dir=self.folder.name))
                seeded = self.start("seed")
                user = self.app_user(seeded)
                self.start("revoke")
                response = json.loads((self.state / "response-revoke.json").read_text())
                self.assertIn("success", json.dumps(response["body"]))
                # Nothing saved the delete: diyHue's files and the snapshot keep the key.
                self.assertIn(user, (self.state / "config.yaml").read_text())
                self.assertIn(user, (self.state / "hue-identity.json").read_text())
                if lost:
                    (self.state / lost).unlink()
                again = self.start("again")
                self.assertNotIn(user, again["users"])
                self.assertNotIn(user, (self.state / "config.yaml").read_text())
                self.assertNotIn(user, (self.state / "hue-identity.json").read_text())
                self.assertNotIn(user, (self.state / "hue-revoked.json").read_text())
                # The removed user's key is not written to the request log.
                self.assertNotIn(user, (self.state / "requests.jsonl").read_text())
                # The user's scene stays, owned by the bridge's own user.
                scene = [value for value in again["scenes"].values()
                         if value[1] == "Snapshot fixture"]
                self.assertEqual(len(scene), 1)
                self.assertNotEqual(scene[0][2], user)

    def test_removing_the_bridges_own_user_does_not_stop_the_next_start(self):
        # The bridge user is created again at every start, as before revocations
        # were recorded; its removal is not recorded.
        seeded = self.start("seed")
        probe = next(name for name, user in seeded["users"].items()
                     if user["name"].startswith("LightsCanCommunicateV2Probe"))
        self.start("revoke-own")
        self.assertFalse((self.state / "hue-revoked.json").exists())
        again = self.start("again")
        self.assertIn(probe, again["users"])
        self.assertEqual(sorted(again["scenes"]), sorted(seeded["scenes"]))

    def test_an_unreadable_record_stops_the_bridge_until_it_is_repaired(self):
        seeded = self.start("seed")
        user = self.app_user(seeded)
        self.start("revoke")
        record = self.state / "hue-revoked.json"
        kept = record.read_text()
        record.write_text("not json")
        stopped = self.run_phase("again")
        self.assertEqual(stopped.returncode, 78, stopped.stderr[-2500:])
        self.assertFalse((self.state / "facts-again.json").exists())
        status = json.loads((self.state / "hue-runtime.json").read_text())
        self.assertEqual(status["problems"], ["hue-revoked.json:revocation record:unreadable"])
        self.assertEqual(record.read_text(), "not json")
        record.write_text(kept)
        self.assertNotIn(user, self.start("again")["users"])
        self.assertFalse((self.state / "hue-runtime.json").exists())

    def test_a_removal_that_diyhue_does_not_carry_out_is_withdrawn(self):
        seeded = self.start("seed")
        user = self.app_user(seeded)
        self.start("revoke-lost")
        self.assertEqual(json.loads((self.state / "hue-revoked.json").read_text())["revoked"], [])
        self.assertIn(user, self.start("again")["users"])

    def test_a_new_pairing_never_gets_a_removed_name(self):
        seeded = self.start("seed")
        user = self.app_user(seeded)
        self.start("revoke")
        (self.state / "reuse-name").write_text(user)
        again = self.start("repair")
        paired = json.loads((self.state / "response-repair.json").read_text())
        name = paired[0]["success"]["username"]
        self.assertNotEqual(name, user)
        self.assertIn(name, again["users"])
        self.assertNotIn(user, again["users"])
        self.assertNotIn(user, self.start("again")["users"])

    def test_an_indeterminate_record_refuses_the_delete_and_restarts_the_gateway(self):
        self.start("seed")
        self.start("revoke-indeterminate")
        result = json.loads((self.state / "response-revoke-indeterminate.json").read_text())
        # The failed request log turns the 503 into Flask's 500; the restart follows.
        self.assertEqual(result, {"status": 500, "before_close": 0, "restarts": 1})

    def test_a_pairing_holds_the_shared_lock_only_after_its_body_is_read(self):
        self.start("seed")
        self.start("pair-lock")
        result = json.loads((self.state / "pair-lock.json").read_text())
        self.assertEqual(result["seen"][0], ["acquire", True])
        self.assertEqual(result["seen"][1], ["release", result["before"]])
        status, body = result["large"]
        self.assertEqual(status, 413, body)
        self.assertIsInstance(body, list, body)
        self.assertEqual(body[0]["error"]["type"], 2)
        self.assertEqual(result["users"].count("Hue#iPad"), 1)
        # The large pairing never took the lock; the removal took it without its body.
        self.assertEqual([item[0] for item in result["seen"]],
                         ["acquire", "release", "acquire", "release"])
        self.assertEqual(result["seen"][2], ["acquire", False])

    def test_a_chunked_pairing_body_over_the_limit_is_refused_whole(self):
        self.start("seed")
        self.start("pair-chunked")
        result = json.loads((self.state / "pair-chunked.json").read_text())
        self.assertEqual(result["status"], 413, result["body"])
        self.assertNotIn("Hue#Chunked", result["users"])

    def test_pairing_is_refused_while_the_record_cannot_be_read(self):
        seeded = self.start("seed")
        paired = self.start("pair-unreadable")
        response = json.loads((self.state / "response-pair-unreadable.json").read_text())
        self.assertEqual(response["status"], 503)
        self.assertEqual(response["body"][0]["error"]["type"], 901)
        self.assertEqual(paired["users"], seeded["users"])

    def test_a_revocation_that_cannot_be_recorded_is_refused(self):
        seeded = self.start("seed")
        user = self.app_user(seeded)
        refused = self.start("revoke-refused")
        response = json.loads((self.state / "response-revoke-refused.json").read_text())
        self.assertEqual(response["status"], 503)
        self.assertEqual(response["body"][0]["error"]["type"], 901)
        self.assertNotIn(user, json.dumps(response["body"]))
        self.assertIn(user, refused["users"])
        self.assertIn(user, self.start("again")["users"])

    def test_a_lost_scenes_file_keeps_the_room_scene_states(self):
        seeded = self.start("seed")
        scene = next(key for key, value in seeded["scenes"].items()
                     if value[1] == "Snapshot fixture")
        kept = self.state / "scene-light-states.json"
        kept.write_text(json.dumps({scene: {"9": {"on": True}}}))
        (self.state / "scenes.yaml").unlink()
        self.start("restored")
        self.assertEqual(json.loads(kept.read_text()), {scene: {"9": {"on": True}}})

    def test_the_snapshot_before_a_loss_stays_as_the_previous_one(self):
        self.start("seed")
        snapshot = self.state / "hue-identity.json"
        before = snapshot.read_text()
        (self.state / "groups.yaml").unlink()
        self.start("restored")
        previous = self.state / "hue-identity.prev.json"
        self.assertEqual(previous.read_text(), before)
        self.assertEqual(stat.S_IMODE(previous.stat().st_mode), 0o600)

    def test_a_scene_dropped_by_the_loader_comes_back_from_its_own_file(self):
        # The scenes file is diyHue's record; the snapshot may lack the scene (a
        # snapshot written for a primary save that then failed).
        seeded = self.start("seed")
        snapshot = self.state / "hue-identity.json"
        data = json.loads(snapshot.read_text())
        data["scenes"] = {}
        snapshot.write_text(json.dumps(data))
        (self.state / "groups.yaml").unlink()
        self.assertEqual(self.start("restored"), seeded)

    def test_an_empty_or_broken_settings_file_is_a_lost_file(self):
        # diyHue itself cannot start with an empty, blank or unparsable config.yaml:
        # the bootstrap sets it aside, then the users come back from the snapshot.
        for content in ("{}\n", "", "whitelist: [\n", "name: Office\n"):
            with self.subTest(content=content):
                self.state = Path(tempfile.mkdtemp(prefix="state-", dir=self.folder.name))
                seeded = self.start("seed")
                (self.state / "config.yaml").write_text(content)
                self.assertEqual(self.start("restored"), seeded)
                self.assertEqual((self.state / "config.yaml.lost").read_text(), content)

    def test_a_lost_whitelist_keeps_the_other_settings(self):
        # diyHue loads a settings file without a whitelist; only the users are lost.
        seeded = self.start("seed")
        (self.state / "config.yaml").write_text(
            "swversion: '1978545030'\napiversion: 1.78.0\nname: Kept bridge\n")
        self.assertEqual(self.start("restored"), seeded)
        self.assertFalse((self.state / "config.yaml.lost").exists())
        self.assertIn("name: Kept bridge", (self.state / "config.yaml").read_text())

    def test_an_empty_scenes_file_is_not_a_lost_file(self):
        self.start("seed")
        (self.state / "scenes.yaml").write_text("{}\n")
        restored = self.start("restored")
        self.assertNotIn("Snapshot fixture", [scene[1] for scene in restored["scenes"].values()])
        self.assertFalse((self.state / "hue-identity.prev.json").exists())

    def test_pairing_scenes_and_ids_survive_lost_diyhue_files(self):
        seeded = self.start("seed")
        self.assertIn("Snapshot fixture", [scene[1] for scene in seeded["scenes"].values()])
        snapshot = self.state / "hue-identity.json"
        self.assertEqual(stat.S_IMODE(snapshot.stat().st_mode), 0o600)
        self.lose_diyhue_files()
        restored = self.start("restored")
        self.maxDiff = None
        self.assertEqual(restored, seeded)

    def test_a_deleted_user_and_scene_do_not_come_back(self):
        self.start("seed")
        deleted = self.start("delete")
        self.assertNotIn("Hue#iPhone", [user["name"] for user in deleted["users"].values()])
        self.assertNotIn("Snapshot fixture", [scene[1] for scene in deleted["scenes"].values()])
        self.lose_diyhue_files()
        self.assertEqual(self.start("restored"), deleted)

    def test_a_snapshot_of_another_bridge_is_not_restored(self):
        seeded = self.start("seed")
        snapshot = self.state / "hue-identity.json"
        data = json.loads(snapshot.read_text())
        data["bridgeid"] = "001788FFFE0000AA"
        snapshot.write_text(json.dumps(data))
        self.lose_diyhue_files()
        fresh = self.start("restored")
        self.assertNotIn("Hue#iPhone", [user["name"] for user in fresh["users"].values()])
        self.assertEqual(fresh["bridgeid"], seeded["bridgeid"])
        self.assertEqual(fresh["lights"], seeded["lights"])

    def test_files_that_diyhue_still_has_are_not_merged_into(self):
        self.start("seed")
        snapshot = self.state / "hue-identity.json"
        kept = json.loads(snapshot.read_text())
        deleted = self.start("delete")
        # An older snapshot that still lists the deleted user and scene.
        snapshot.write_text(json.dumps(kept))
        self.assertEqual(self.start("restored"), deleted)


if __name__ == "__main__":
    unittest.main()
