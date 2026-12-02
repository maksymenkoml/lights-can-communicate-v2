"""Replay one Hue parity fixture against the real bootstrap (pinned diyHue image only).

Usage: python3 hue_parity_replay.py <state dir> <bootstrap.py> <fixture.json> <result.json>

A synthetic flow may also hold ``{"studio": {row id: positionCm}}`` steps: a Light
Studio save that moves those rows.

The bootstrap runs with the six-light desk and the Entertainment area, its main loop
replaced by the replay. Each request of the fixture is sent through the Flask test
client with the placeholders resolved to this bridge's ids; each response and the
final state are written normalized, for the test to compare.
"""

import ast
import json
import os
import sys
import threading
import traceback
from pathlib import Path

state_dir, source, fixture_path, result_path = sys.argv[1:]
state = Path(state_dir)
os.environ.update(CONFIG_PATH=str(state), IP="127.0.0.1", MAC="00:17:88:00:fa:01",
                  DEBUG="false", PROBE_HUE_STRIP="true", PROBE_HUE_PLAY="true",
                  PROBE_ENTERTAINMENT="true", PROBE_GOVEE_GRADIENT="true",
                  PROBE_LIVE_OUTPUT="false", PROBE_ADAPTER_URL="http://127.0.0.1:19880")
sys.path.insert(0, str(Path(source).parent))
sys.argv = [source, "--docker"]

import bridge_output  # noqa: E402


class NoLiveOutput:
    def __init__(self, *args, **kwargs):
        raise AssertionError("Live output forbidden in the parity replay")


bridge_output.BridgeOutput = NoLiveOutput

from hue_parity import STATE_TYPES, Normalizer, roles  # noqa: E402

# A key no bridge knows, for a fixture's rejected requests.
INVALID_KEY = "replay-invalid-key"


def body_of(response):
    data = response.get_data(as_text=True)
    try:
        return json.loads(data)
    except ValueError:
        return data


def events(response, epoch, start, until):
    """The data of the event frames after journal sequence ``start`` up to ``until``."""
    frames = []
    try:
        if until <= start:
            return frames
        for chunk in response.response:
            text = chunk.decode() if isinstance(chunk, bytes) else chunk
            for frame in text.split("\n\n"):
                lines = dict(line.split(": ", 1) for line in frame.splitlines() if ": " in line)
                if "data" in lines:
                    frames.append(json.loads(lines["data"]))
                if lines.get("id") == f"{epoch}:{until}":
                    return frames
        return frames
    finally:
        response.close()


def replay(g):
    fixture = json.loads(Path(fixture_path).read_text())
    client = g["app"].test_client()
    probe = g["api_key"]
    listing = client.get("/clip/v2/resource",
                         headers={"hue-application-key": probe}).get_json()["data"]
    config = g["config"]
    normalizer = Normalizer(roles(listing), bridge_id=config["config"]["bridgeid"])
    # Each key a flow presents before it learns one from an answer is bound by the
    # fixture: the probe user's key, or one the bridge rejects.
    for placeholder, binding in fixture.get("keys", {}).items():
        normalizer.bind(placeholder, {"probe": probe, "invalid": INVALID_KEY}[binding])
    marks = {}
    results = []

    def exchange(sent):
        path = normalizer.resolve(sent["path"])
        # The probe token opens the pairing window like the bridge's link button.
        headers = {key: g["token"] if value == "<probe-token>"
                   else normalizer.resolve(value)
                   for key, value in sent.get("headers", {}).items()}
        start = None
        if "Last-Event-ID" in headers:
            start = marks[headers["Last-Event-ID"]]
            headers["Last-Event-ID"] = f"{g['event_journal'].epoch}:{start}"
        body = sent.get("body")
        if body is not None:
            body = normalizer.resolve(body)
        normalizer.add_secrets(name for name in config["apiUsers"])
        normalizer.add_secrets(user.client_key for user in config["apiUsers"].values())
        if path.startswith("/eventstream/"):
            journal = g["event_journal"]
            until = journal.position()
            response = client.get(path, headers=headers, buffered=False)
            frames = events(response, journal.epoch,
                            until if start is None else start, until)
            received = {"status": response.status_code, "mimetype": response.mimetype,
                        "body": frames}
        else:
            response = client.open(path, method=sent["method"], headers=headers, json=body)
            received = {"status": response.status_code, "mimetype": response.mimetype,
                        "body": body_of(response)}
            # A client follows a redirect by its header, not by the page body.
            if "Location" in response.headers:
                received["location"] = response.headers["Location"]
        return received

    class WatchedLock:
        """The placement lock, watched: ``blocked`` is set when the update thread tries
        to take it while another thread holds it, and ``taken`` records whether the
        read had collected its places by the time the update got it."""

        def __init__(self, lock):
            self.lock = lock
            self.blocked = threading.Event()
            self.collected = threading.Event()
            self.taken = []

        def __enter__(self):
            watched = threading.current_thread().name == "update"
            if watched and self.lock.locked():
                self.blocked.set()
            self.lock.acquire()
            if watched:
                self.taken.append(self.collected.is_set())

        def __exit__(self, *error):
            self.lock.release()

    def during(sent, other):
        """``(answer to sent, answer to other)``: ``other`` is sent in the middle of
        ``sent``, on its own thread: once the desk area is serialized (the default), or
        (``"at": "positions"``) as soon as the first place of a desk light is read, so
        it meets the read in the middle of collecting the places: the update is then
        held back until they and the update count are collected. It is accepted before
        the read's answer is finished either way."""
        answers = []
        area_class = g["EntertainmentConfiguration"].EntertainmentConfiguration
        original_area = area_class.getV2Api
        original = {name: g[name] for name in
                    ("desk_place", "desk_locations", "desk_snapshot", "desk_placement_lock")}
        lock = WatchedLock(original["desk_placement_lock"])
        worker = threading.Thread(
            target=lambda: answers.__setitem__(0, exchange(other["request"])), name="update")

        def start():
            if not answers:
                answers.append(None)
                worker.start()

        def serialize(area):
            result = original_area(area)
            if area.id_v2 == g["GROUP_ID"]:
                start()
                worker.join(timeout=30)
            return result

        def place(*arguments):
            result = original["desk_place"](*arguments)
            if not answers:
                start()
                # The update thread must be waiting for the lock this read holds (checked
                # at the end: an error here would only make the answer a 500).
                lock.blocked.wait(timeout=10)
            return result

        def snapshot(*arguments):
            result = original["desk_snapshot"](*arguments)
            lock.collected.set()
            return result

        def locations(*arguments):
            # The places are collected: the update, held at the lock until now, runs.
            worker.join(timeout=30)
            return original["desk_locations"](*arguments)

        if other.get("at") == "positions":
            g.update(desk_place=place, desk_locations=locations, desk_snapshot=snapshot,
                     desk_placement_lock=lock)
        else:
            area_class.getV2Api = serialize
        try:
            answer = exchange(sent)
        finally:
            area_class.getV2Api = original_area
            g.update(original)
        worker.join(timeout=30)
        if other.get("at") == "positions":
            assert lock.blocked.is_set(), "The update did not wait for the lock"
            assert lock.taken and lock.taken[0], (
                "The update took the lock before the read collected its places")
        return answer, answers[0]

    for step in fixture["steps"]:
        if "studio" in step:
            # A Light Studio save: each named row moves to its new place.
            rooms = g["layout_store"]
            with rooms.editing:
                for light, position in step["studio"].items():
                    room = rooms.room_of(light)
                    layout = rooms.store(room).snapshot()
                    for row in layout["devices"]:
                        if row["id"] == light:
                            row["positionCm"] = position
                    rooms.save(room, layout)
            results.append({"studio": step["studio"]})
            continue
        if "mark" in step:
            marks[step["mark"]] = g["event_journal"].position()
            results.append({"mark": step["mark"]})
            continue
        sent = step["request"]
        if "during" in step:
            # A second request arrives while this one's answer is being made: it runs
            # after the desk area is serialized and before the answer is sent.
            received = during(sent, step["during"])
            results.append({"request": step["during"]["request"],
                            "response": normalizer.normalize(received[1])})
            received = received[0]
        else:
            received = exchange(sent)
        normalizer.add_secrets(name for name in config["apiUsers"])
        normalizer.add_secrets(user.client_key for user in config["apiUsers"].values())
        normalizer.add_private(user.name for user in config["apiUsers"].values())
        result = {"request": sent, "response": normalizer.normalize(received)}
        if step.get("setup"):
            # A step the capture did not record, kept as such in the expected side.
            result["setup"] = True
        results.append(result)
    after = client.get("/clip/v2/resource",
                       headers={"hue-application-key": probe}).get_json()["data"]
    types = fixture.get("state_types", STATE_TYPES)
    kept = [item for item in after if item["type"] in types]
    kept.sort(key=lambda item: (item["type"], normalizer.normalize(item["id"])))
    Path(result_path).write_text(json.dumps(
        {"steps": results, "state": normalizer.normalize(kept)}, indent=1, sort_keys=True))
    # What a capture must never hold: every key, client key and token, the bridge id.
    secrets = [g["token"], config["config"]["bridgeid"]]
    for name, user in config["apiUsers"].items():
        secrets += [name, user.client_key or ""]
    Path(f"{result_path}.secrets").write_text(json.dumps([value for value in secrets if value]))


def fixture_main(g):
    failures = []

    def run():
        try:
            replay(g)
        except BaseException as error:
            failures.append(error)
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(timeout=60)
    assert not thread.is_alive(), "Replay did not finish"
    if failures:
        raise failures[0]


class ReplaceMain(ast.NodeTransformer):
    count = 0

    def visit_Call(self, node):
        if isinstance(node.func, ast.Name) and node.func.id == "main" and not node.args:
            self.count += 1
            call = ast.Call(func=ast.Name(id="__fixture_main", ctx=ast.Load()),
                            args=[ast.Call(func=ast.Name(id="globals", ctx=ast.Load()),
                                           args=[], keywords=[])], keywords=[])
            return ast.copy_location(call, node)
        return self.generic_visit(node)


tree = ast.parse(Path(source).read_text(), filename=source)
replace = ReplaceMain()
tree = ast.fix_missing_locations(replace.visit(tree))
assert replace.count == 1
namespace = {"__name__": "__main__", "__file__": source, "__fixture_main": fixture_main}
try:
    exec(compile(tree, source, "exec"), namespace)
except BaseException:
    traceback.print_exc()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(1)
os._exit(0)
