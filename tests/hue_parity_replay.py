"""Replay one Hue parity fixture against the real bootstrap (pinned diyHue image only).

Usage: python3 hue_parity_replay.py <state dir> <bootstrap.py> <fixture.json> <result.json>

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
    for step in fixture["steps"]:
        if "mark" in step:
            marks[step["mark"]] = g["event_journal"].position()
            results.append({"mark": step["mark"]})
            continue
        sent = step["request"]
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
            if sent.get("keep_length"):
                # Send the body with an explicit Content-Length the server keeps
                # whatever the Transfer-Encoding says (capture tests only).
                data = json.dumps(body).encode()
                response = client.open(path, method=sent["method"], headers=headers, data=data,
                                       content_type="application/json",
                                       environ_overrides={"CONTENT_LENGTH": str(len(data))})
            else:
                response = client.open(path, method=sent["method"], headers=headers, json=body)
            received = {"status": response.status_code, "mimetype": response.mimetype,
                        "body": body_of(response)}
        normalizer.add_secrets(name for name in config["apiUsers"])
        normalizer.add_secrets(user.client_key for user in config["apiUsers"].values())
        normalizer.add_private(user.name for user in config["apiUsers"].values())
        results.append({"request": sent, "response": normalizer.normalize(received)})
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
