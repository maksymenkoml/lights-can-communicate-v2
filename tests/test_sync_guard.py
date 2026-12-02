"""The Sync guard restarts Sync on the box when frames do not reach the adapter."""

import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
from sync_guard import RESTART_PAUSES, STALL_SECONDS, SyncGuard, stream_state_of  # noqa: E402


class Box:
    """A Sync Box as SyncBox shows it; `drops` makes it give up Sync after a Start."""

    def __init__(self, syncing=True):
        self.syncing = syncing
        self.state = "ready"
        self.calls = []
        self.drops = False

    def status(self):
        return {"state": self.state, "syncing": self.syncing}

    def set_sync(self, active):
        self.calls.append(active)
        self.syncing = active and not self.drops
        return 200, self.status()


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class SyncGuardTests(unittest.TestCase):
    def setUp(self):
        self.box = Box()
        self.stream = "active"
        self.clock = Clock()
        self.guard = SyncGuard(self.box, lambda: self.stream, clock=self.clock,
                               sleep=self.clock.sleep)

    def run_for(self, seconds, step=5.0):
        restarts = 0
        end = self.clock.now + seconds
        while self.clock.now < end:
            self.clock.now += step
            restarts += self.guard.tick()
        return restarts

    def test_sync_with_frames_is_left_alone(self):
        self.assertEqual(self.run_for(300), 0)
        self.assertEqual(self.box.calls, [])
        self.assertEqual(self.guard.public(), {})

    def test_sync_without_frames_is_restarted_after_20_s(self):
        self.stream = "waiting"
        self.assertEqual(self.run_for(15), 0)
        self.assertEqual(self.run_for(10), 1)
        self.assertEqual(self.box.calls, [False, True], "Stop, then Start")
        self.assertEqual(self.guard.public(), {"recovery": "restarting"})
        self.stream = "active"
        self.run_for(5)
        self.assertEqual(self.guard.public(), {}, "frames are back")

    def test_restarts_are_spaced_and_end_after_six(self):
        self.stream = "off"
        times = []
        start = self.clock.now
        end = self.clock.now + 1200
        while self.clock.now < end:
            self.clock.now += 5
            if self.guard.tick():
                times.append(self.clock.now)
        self.assertEqual(len(times), 6)
        gaps = [b - a for a, b in zip(times, times[1:])]
        self.assertGreaterEqual(gaps[0], 50 - RESTART_PAUSES[0])
        self.assertGreater(gaps[-1], gaps[0], "the pauses grow")
        self.assertLess(times[-1] - start, 660, "all tries within about ten minutes")
        self.assertGreater(times[-1] - start, 360, "the last try outlasts the box back-off")
        self.assertEqual(self.guard.public(), {"recovery": "failed"})

    def test_the_quiet_time_between_stop_and_start_grows(self):
        self.stream = "off"
        pauses = []
        sleep = self.guard.sleep
        self.guard.sleep = lambda seconds: (pauses.append(seconds), sleep(seconds))
        self.run_for(1200)
        self.assertEqual(pauses, list(RESTART_PAUSES))

    def test_a_box_that_drops_sync_right_after_a_start_is_started_again(self):
        self.box.syncing = False
        self.guard.started()
        self.box.drops = True
        self.assertEqual(self.run_for(25), 1, "the dropped Start is retried")
        self.assertFalse(self.box.syncing, "the bridge is still warming up")
        self.box.drops = False
        self.stream = "active"
        self.assertEqual(self.run_for(60), 1, "the next try after a pause")
        self.assertTrue(self.box.syncing)
        self.run_for(5)
        self.assertEqual(self.guard.public(), {})

    def test_a_stop_is_never_undone(self):
        self.guard.started()
        self.run_for(40)
        self.box.syncing = False  # stopped in the Hue app long after the Start
        self.assertEqual(self.run_for(120), 0)
        self.guard.started()
        self.guard.stopped()
        self.box.syncing = False  # the owner's Stop from Light Studio
        self.assertEqual(self.run_for(60), 0)
        self.assertEqual(self.box.calls, [])

    def test_sync_started_elsewhere_and_stopped_is_not_restarted(self):
        self.run_for(10)
        self.box.syncing = False
        self.assertEqual(self.run_for(60), 0)

    def test_nothing_is_done_when_the_adapter_is_down_or_another_app_streams(self):
        for stream in ("unknown", "foreign", "paused", None):
            self.stream = stream
            self.assertEqual(self.run_for(200), 0, stream)
        self.assertEqual(self.box.calls, [])

    def test_sync_with_every_light_off_is_not_a_stall(self):
        self.stream = "blocked"
        self.assertEqual(self.run_for(600), 0, "no restart over ten minutes")
        self.assertEqual(self.box.calls, [])
        self.assertEqual(self.guard.public(), {})

    def test_lights_back_on_without_frames_start_the_stall_clock_then(self):
        self.stream = "blocked"
        self.run_for(600)
        self.stream = "waiting"
        self.assertEqual(self.run_for(STALL_SECONDS - 5), 0, "the clock starts on their return")
        self.assertEqual(self.run_for(10), 1)
        self.assertEqual(self.box.calls, [False, True])

    def test_a_recovery_under_way_ends_when_the_lights_go_off(self):
        self.stream = "waiting"
        self.run_for(25)
        self.assertEqual(self.guard.public(), {"recovery": "restarting"})
        self.box.calls.clear()
        self.stream = "blocked"
        self.assertEqual(self.run_for(600), 0)
        self.assertEqual(self.box.calls, [])
        self.assertEqual(self.guard.public(), {})
        # The tries begin again from the first, from the moment the lights return.
        self.stream = "waiting"
        self.assertEqual(self.run_for(10), 0)
        self.assertEqual(self.run_for(STALL_SECONDS), 1)

    def test_the_guard_reads_blocked_from_the_sync_status(self):
        off = [{"role": "govee-left", "code": "owner_off"},
               {"role": "govee-right", "code": "native_off"},
               {"role": "hue-monitor", "code": "native_off"}]
        lamps = {name: {"included": True} for name in ("govee-left", "govee-right", "hue-monitor")}
        lamps["play-left"] = {"included": False}
        live = {"sync": {"state": "waiting", "reason": "native_unavailable", "blockers": off},
                "lamps": lamps}
        self.assertEqual(stream_state_of(live), "blocked", "every Sync light is off")
        some = {**live, "sync": {**live["sync"], "blockers": off[:2]}}
        self.assertEqual(stream_state_of(some), "waiting", "one Sync light can still take frames")
        unknown = {"role": "hue-monitor", "code": "native_stale"}
        stale = {**live, "sync": {**live["sync"], "blockers": [*off[:2], unknown]}}
        self.assertEqual(stream_state_of(stale), "waiting", "unknown is not off")
        for state in ("active", "foreign", "unknown"):
            other = {**live, "sync": {**live["sync"], "state": state}}
            self.assertEqual(stream_state_of(other), state)
        self.assertEqual(stream_state_of({"sync": {"state": "waiting"}, "lamps": {}}), "waiting")
        self.assertIsNone(stream_state_of({}))
        self.assertIsNone(stream_state_of(None))

    def test_an_off_stream_with_every_sync_light_off_is_blocked_too(self):
        # "off": the adapter sees no source streaming while the box reports Sync on. The
        # status lists the light blockers in this state as in "waiting".
        off = [{"role": "govee-left", "code": "owner_off"},
               {"role": "hue-monitor", "code": "native_off"}]
        lamps = {name: {"included": True} for name in ("govee-left", "hue-monitor")}
        live = {"sync": {"state": "off", "reason": "native_unavailable", "blockers": off},
                "lamps": lamps}
        self.assertEqual(stream_state_of(live), "blocked")
        able = {**live, "sync": {**live["sync"], "blockers": off[:1]}}
        self.assertEqual(stream_state_of(able), "off", "one Sync light can take frames")
        self.assertEqual(stream_state_of({"sync": {"state": "off"}, "lamps": {}}), "off")
        # The guard acts on both: a blocked stream never restarts, an off one does.
        self.stream = stream_state_of(live)
        self.assertEqual(self.run_for(600), 0)
        self.assertEqual(self.box.calls, [])
        self.stream = stream_state_of(able)
        self.assertEqual(self.run_for(25), 1, "a light that can take frames: the stall is real")
        self.assertEqual(self.box.calls, [False, True])

    def test_a_bridge_restart_with_every_light_off_still_starts_sync_again(self):
        # The restart stops Sync on the box; the recovery does not read the stream state.
        self.bridge_guard()
        self.stream = "blocked"
        self.assertEqual(self.restart_bridge() + self.run_for(10), 1)
        self.assertEqual(self.box.calls, [False, True])

    def test_nothing_is_done_while_the_box_is_offline_or_switching(self):
        self.stream = "waiting"
        self.box.state = "offline"
        self.assertEqual(self.run_for(200), 0)
        self.box.state = "ready"
        self.box.status = lambda: {"state": "ready", "syncing": True, "changing": False}
        self.assertEqual(self.run_for(200), 0)

    def test_the_owners_start_resets_a_failed_recovery(self):
        self.stream = "off"
        self.run_for(1200)
        self.assertEqual(self.guard.public(), {"recovery": "failed"})
        self.guard.started()
        self.assertEqual(self.guard.public(), {})

    def bridge_guard(self):
        self.frames = 5000
        guard = SyncGuard(self.box, lambda: self.stream, lambda: self.frames,
                          clock=self.clock, sleep=self.clock.sleep)
        self.guard = guard
        self.run_for(30)
        return guard

    def restart_bridge(self):
        """The box stops Sync as the bridge goes down; the bridge returns counting from 0."""
        self.box.syncing = False
        self.stream = "off"
        self.frames = None
        restarts = self.run_for(5)
        self.frames = 0
        return restarts

    def test_sync_stopped_by_a_bridge_restart_is_started_again(self):
        self.bridge_guard()
        self.assertEqual(self.restart_bridge() + self.run_for(10), 1)
        self.assertEqual(self.box.calls, [False, True])
        self.assertTrue(self.box.syncing)

    def test_a_bridge_restart_seen_only_by_its_counter_counts_too(self):
        self.bridge_guard()
        self.box.syncing = False
        self.stream = "off"
        self.run_for(5)
        self.frames = 3  # the bridge was back before the next check
        self.assertEqual(self.run_for(10), 1)

    def test_a_stop_while_the_bridge_runs_stays_even_if_it_restarts_soon_after(self):
        self.bridge_guard()
        self.box.syncing = False  # stopped in the Hue app, the bridge undisturbed
        self.run_for(20)
        self.assertEqual(self.restart_bridge() + self.run_for(120), 0)
        self.assertEqual(self.box.calls, [])

    def test_the_owners_stop_during_a_recovery_pause_is_kept(self):
        self.stream = "off"
        self.run_for(25)  # first try
        self.box.calls.clear()

        def pause(seconds):
            self.clock.now += seconds
            self.guard.stopped()  # the owner's Stop from Light Studio meanwhile
            self.box.syncing = False

        self.guard.sleep = pause
        self.assertEqual(self.run_for(120), 0)
        self.assertEqual(self.box.calls, [False], "the guard's Stop, but no Start after it")

    def test_a_stop_while_the_bridge_runs_is_kept_even_if_it_restarts_later(self):
        self.bridge_guard()
        self.box.syncing = False  # stopped in the Hue app
        self.run_for(60)
        self.restart_bridge()
        self.assertEqual(self.run_for(120), 0)
        self.assertEqual(self.box.calls, [])

    def test_a_bridge_restart_while_sync_is_off_starts_nothing(self):
        self.box.syncing = False
        self.bridge_guard()
        self.restart_bridge()
        self.assertEqual(self.run_for(120), 0)

    def test_run_survives_a_failing_check_and_stops(self):
        calls = []

        def broken():
            calls.append(1)
            raise OSError("box gone")

        self.box.status = broken
        stop = threading.Event()
        guard = SyncGuard(self.box, lambda: "waiting")
        import sync_guard
        original = sync_guard.TICK_SECONDS
        sync_guard.TICK_SECONDS = 0.01
        try:
            worker = threading.Thread(target=guard.run, args=(stop,))
            worker.start()
            while len(calls) < 3:
                threading.Event().wait(0.01)
            stop.set()
            worker.join(1)
        finally:
            sync_guard.TICK_SECONDS = original
        self.assertFalse(worker.is_alive())


if __name__ == "__main__":
    unittest.main()
