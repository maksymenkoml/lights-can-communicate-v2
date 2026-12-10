"""Light Studio runs light changes one by one and pauses Sync around them."""

import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "studio"))
from light_changes import LightChanges  # noqa: E402

ENROLL = "/lights/enroll"
REMOVE = "/lights/remove"
LAMP_A = "device-" + "a" * 32
LAMP_B = "device-" + "b" * 32


class Clock:
    """A clock whose sleep advances it, so waits cost no real time."""

    def __init__(self):
        self.now = 0.0
        self.lock = threading.Lock()

    def __call__(self):
        with self.lock:
            return self.now

    def sleep(self, seconds):
        with self.lock:
            self.now += seconds


class Core:
    """The adapter and the Sync Box as Light Studio sees them. ``sync`` is the Sync Box
    syncing; ``cleanup`` is the adapter still releasing the lamps without it."""

    def __init__(self, sync=False):
        self.sync = sync
        self.cleanup = False
        self.stop_answer = (200, {})
        self.enrolled = set()
        self.posts = []
        self.sync_calls = []
        self.answers = []
        self.lights_answers = []
        self.resume_answer = (200, {})
        self.on_post = None
        self.lock = threading.Lock()

    def post(self, route, light_id):
        with self.lock:
            self.posts.append((route, light_id))
            if self.on_post:
                self.on_post(route, light_id)
            if self.answers:
                return self.answers.pop(0)
            if route == ENROLL:
                self.enrolled.add(light_id)
            else:
                self.enrolled.discard(light_id)
            return 200, {"accepted": True, "restarting": True, "id": light_id}

    def sync_active(self):
        with self.lock:
            return self.sync or self.cleanup

    def box_syncing(self):
        with self.lock:
            return self.sync

    def set_sync(self, active):
        with self.lock:
            self.sync_calls.append(active)
            if not active:
                if self.stop_answer[0] == 200:
                    self.sync = False
                return self.stop_answer
            if self.resume_answer[0] == 200:
                self.sync = True
            return self.resume_answer

    def lights(self):
        with self.lock:
            if self.lights_answers:
                return self.lights_answers.pop(0)
            return set(self.enrolled)


class LightChangesTest(unittest.TestCase):
    def make(self, core, **options):
        clock = Clock()
        options.setdefault("log", lambda *_: None)
        changes = LightChanges(core.post, core.sync_active, core.set_sync, core.lights,
                               box_syncing=core.box_syncing, clock=clock,
                               sleep=clock.sleep, **options)
        changes.start()
        self.addCleanup(changes.stop)
        return changes

    def settle(self, changes):
        """Wait, in real time, until the worker is done with a Sync pause."""
        for _ in range(500):
            if not changes.status()["sync_paused"]:
                return
            threading.Event().wait(0.01)
        self.fail("The worker never finished its Sync pause")

    def test_a_change_without_sync_posts_once_and_never_touches_sync(self):
        core = Core(sync=False)
        changes = self.make(core)
        self.assertEqual(changes.submit(ENROLL, LAMP_A),
                         (200, {"accepted": True, "restarting": True, "id": LAMP_A}))
        self.assertEqual(core.posts, [(ENROLL, LAMP_A)])
        self.assertEqual(core.sync_calls, [])
        self.assertEqual(changes.status(), {"sync_paused": False, "sync_resume_failed": False})

    def test_a_change_during_sync_pauses_and_resumes_once(self):
        core = Core(sync=True)
        changes = self.make(core)
        status, _ = changes.submit(ENROLL, LAMP_A)
        self.assertEqual(status, 200)
        self.settle(changes)
        self.assertEqual(core.sync_calls, [False, True])
        self.assertEqual(core.posts, [(ENROLL, LAMP_A)])
        self.assertTrue(core.sync)
        self.assertEqual(changes.status(), {"sync_paused": False, "sync_resume_failed": False})

    def test_sync_is_stopped_before_the_change_is_sent(self):
        core = Core(sync=True)
        order = []
        core.on_post = lambda *_: order.append(("post", list(core.sync_calls)))
        changes = self.make(core)
        changes.submit(REMOVE, LAMP_A)
        self.settle(changes)
        self.assertEqual(order, [("post", [False])])

    def test_sync_resumes_only_after_the_core_shows_the_change(self):
        core = Core(sync=True)
        core.lights_answers = [set(), set(), None, None]
        seen = []
        original = core.set_sync

        def set_sync(active):
            if active:
                seen.append(len(core.lights_answers))
            return original(active)

        core.set_sync = set_sync
        changes = self.make(core)
        changes.submit(ENROLL, LAMP_A)
        self.settle(changes)
        self.assertEqual(seen, [0])
        self.assertEqual(core.sync_calls, [False, True])

    def test_two_changes_close_together_share_one_pause(self):
        core = Core(sync=True)
        first_posting = threading.Event()
        holder = []

        def hold_first_post(route, light_id):
            # The second change arrives while the first is still being sent.
            if light_id == LAMP_A:
                first_posting.set()
                for _ in range(500):
                    with holder[0]._cond:
                        if holder[0]._queue:
                            return
                    threading.Event().wait(0.01)

        core.on_post = hold_first_post
        changes = self.make(core)
        holder.append(changes)
        answers = {}

        def submit(route, light_id):
            answers[light_id] = changes.submit(route, light_id)

        first = threading.Thread(target=submit, args=(ENROLL, LAMP_A))
        first.start()
        self.assertTrue(first_posting.wait(5))
        second = threading.Thread(target=submit, args=(REMOVE, LAMP_B))
        second.start()
        first.join(5)
        second.join(5)
        self.settle(changes)
        self.assertEqual([status for status, _ in answers.values()], [200, 200])
        self.assertEqual(core.posts, [(ENROLL, LAMP_A), (REMOVE, LAMP_B)])
        self.assertEqual(core.sync_calls, [False, True])

    def test_restarting_is_retried_after_the_core_returns(self):
        core = Core(sync=False)
        core.answers = [(409, {"accepted": False, "reason": "restarting"})]
        core.lights_answers = [set(), None, None, set()]
        changes = self.make(core)
        self.assertEqual(changes.submit(ENROLL, LAMP_A),
                         (200, {"accepted": True, "restarting": True, "id": LAMP_A}))
        self.assertEqual(core.posts, [(ENROLL, LAMP_A)] * 2)

    def test_other_refusals_are_answered_without_a_retry(self):
        core = Core(sync=False)
        core.answers = [(409, {"accepted": False, "reason": "enrolled"})]
        changes = self.make(core)
        self.assertEqual(changes.submit(ENROLL, LAMP_A),
                         (409, {"accepted": False, "reason": "enrolled"}))
        self.assertEqual(len(core.posts), 1)

    def test_a_failed_resume_is_reported(self):
        core = Core(sync=True)
        core.resume_answer = (503, {})
        changes = self.make(core)
        changes.submit(ENROLL, LAMP_A)
        self.settle(changes)
        self.assertEqual(core.sync_calls, [False, True])
        self.assertEqual(changes.status(), {"sync_paused": False, "sync_resume_failed": True})

    def test_a_new_pause_clears_a_failed_resume(self):
        core = Core(sync=True)
        core.resume_answer = (503, {})
        changes = self.make(core)
        changes.submit(ENROLL, LAMP_A)
        self.settle(changes)
        self.assertTrue(changes.status()["sync_resume_failed"])
        core.resume_answer = (200, {})
        core.sync = True
        changes.submit(ENROLL, LAMP_B)
        self.settle(changes)
        self.assertEqual(changes.status(), {"sync_paused": False, "sync_resume_failed": False})

    def test_the_core_never_ready_answers_unavailable(self):
        core = Core(sync=False)
        core.lights = lambda: None
        changes = self.make(core, ready_wait=30.0)
        self.assertEqual(changes.submit(ENROLL, LAMP_A),
                         (503, {"error": "adapter unavailable"}))
        self.assertEqual(core.posts, [])

    def test_a_change_queued_while_resume_waits_shares_the_pause(self):
        core = Core(sync=True)
        in_resume = threading.Event()
        holder = []

        def lights():
            if core.posts and LAMP_A in core.enrolled and not in_resume.is_set():
                # The core has not shown the first change yet; a second one arrives.
                in_resume.set()
                for _ in range(500):
                    with holder[0]._cond:
                        if holder[0]._queue:
                            break
                    threading.Event().wait(0.01)
                return set()
            return set(core.enrolled)

        core.lights = lights
        changes = self.make(core)
        holder.append(changes)
        first = threading.Thread(target=changes.submit, args=(ENROLL, LAMP_A))
        first.start()
        self.assertTrue(in_resume.wait(5))
        answer = changes.submit(ENROLL, LAMP_B)
        first.join(5)
        self.assertEqual(answer[0], 200)
        self.settle(changes)
        self.assertEqual(core.posts, [(ENROLL, LAMP_A), (ENROLL, LAMP_B)])
        self.assertEqual(core.sync_calls, [False, True])

    def test_sync_that_starts_while_the_core_is_away_is_stopped_before_the_post(self):
        core = Core(sync=False)
        order = []
        away = [None, None]

        def lights():
            if away:
                core.sync = True
                return away.pop()
            return set(core.enrolled)

        core.lights = lights
        core.on_post = lambda *_: order.append(list(core.sync_calls))
        changes = self.make(core)
        self.assertEqual(changes.submit(ENROLL, LAMP_A)[0], 200)
        self.settle(changes)
        self.assertEqual(order, [[False]])
        self.assertEqual(core.sync_calls, [False, True])

    def test_a_sync_active_refusal_pauses_sync_and_retries(self):
        core = Core(sync=False)
        core.answers = [(409, {"accepted": False, "reason": "sync_active"})]

        def box_starts(*_):
            # The box started Sync after the worker looked: the adapter refuses.
            core.on_post = None
            core.sync = True

        core.on_post = box_starts
        changes = self.make(core)
        self.assertEqual(changes.submit(ENROLL, LAMP_A),
                         (200, {"accepted": True, "restarting": True, "id": LAMP_A}))
        self.settle(changes)
        self.assertEqual(core.posts, [(ENROLL, LAMP_A)] * 2)
        self.assertEqual(core.sync_calls, [False, True])

    def test_a_change_made_without_a_pause_is_not_awaited_by_a_later_pause(self):
        core = Core(sync=False)
        changes = self.make(core)
        self.assertEqual(changes.submit(ENROLL, LAMP_A)[0], 200)
        core.enrolled.discard(LAMP_A)
        core.sync = True
        self.assertEqual(changes.submit(ENROLL, LAMP_B)[0], 200)
        self.settle(changes)
        self.assertEqual(core.sync_calls, [False, True])
        self.assertEqual(changes.status(), {"sync_paused": False, "sync_resume_failed": False})

    def test_a_removal_resumes_once_the_light_is_gone(self):
        core = Core(sync=True)
        core.enrolled = {LAMP_A}
        changes = self.make(core)
        status, _ = changes.submit(REMOVE, LAMP_A)
        self.assertEqual(status, 200)
        self.settle(changes)
        self.assertEqual(core.sync_calls, [False, True])

    def test_an_adapter_releasing_the_lamps_is_waited_out_without_touching_sync(self):
        core = Core(sync=False)
        core.cleanup = True
        looks = []
        original = core.sync_active

        def sync_active():
            looks.append(True)
            if len(looks) > 3:
                core.cleanup = False
            return original()

        core.sync_active = sync_active
        order = []
        core.on_post = lambda *_: order.append(core.cleanup)
        changes = self.make(core)
        self.assertEqual(changes.submit(ENROLL, LAMP_A)[0], 200)
        self.assertEqual(order, [False])
        self.assertEqual(core.sync_calls, [])
        self.assertEqual(changes.status(), {"sync_paused": False, "sync_resume_failed": False})

    def test_a_stop_the_box_did_not_take_sends_nothing_and_is_never_resumed(self):
        core = Core(sync=True)
        core.stop_answer = (503, {})
        changes = self.make(core)
        # The box keeps syncing: the change is refused, never sent next to Sync.
        self.assertEqual(changes.submit(ENROLL, LAMP_A),
                         (409, {"accepted": False, "reason": "sync_active"}))
        self.assertEqual(core.posts, [])
        self.assertEqual(core.sync_calls, [False])
        self.assertEqual(changes.status(), {"sync_paused": False, "sync_resume_failed": False})

    def test_a_box_that_took_the_stop_but_keeps_syncing_gets_no_change(self):
        core = Core(sync=True)
        box_stop = core.set_sync

        def set_sync(active):
            answer = box_stop(active)
            if not active:
                core.sync = True  # The box answered 200 and still syncs.
            return answer

        core.set_sync = set_sync
        changes = self.make(core)
        self.assertEqual(changes.submit(ENROLL, LAMP_A),
                         (409, {"accepted": False, "reason": "sync_active"}))
        self.assertEqual(core.posts, [])

    def test_an_owner_stop_during_an_automatic_start_is_sent_after_it(self):
        core = Core(sync=True)
        holder, owner, answers = [], [], []
        owner_sent = threading.Event()
        box = core.set_sync

        def set_sync(active):
            if not active and holder and core.posts:
                owner_sent.set()
                return box(active)
            if active:
                # The owner presses Stop while the automatic Start is on its way.
                thread = threading.Thread(target=lambda: answers.append(
                    holder[0].owner_stop(lambda: core.set_sync(False))))
                owner.append(thread)
                thread.start()
                # Without serialisation the owner's Stop reaches the box first.
                owner_sent.wait(0.3)
            return box(active)

        core.set_sync = set_sync
        changes = self.make(core)
        holder.append(changes)
        self.assertEqual(changes.submit(ENROLL, LAMP_A)[0], 200)
        self.settle(changes)
        owner[0].join(5)
        self.assertEqual(answers, [(200, {})])
        self.assertEqual(core.sync_calls, [False, True, False])
        self.assertFalse(core.sync, "the owner's Stop wins")

    def held_start(self, core):
        """The automatic Start waits at the box until the returned event is set; the
        other returned event says it is on its way."""
        sending, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        box = core.set_sync

        def set_sync(active):
            if active:
                sending.set()
                release.wait(10)
            return box(active)

        core.set_sync = set_sync
        return sending, release

    def test_owner_stops_during_a_start_share_one_stop_and_extra_ones_are_busy(self):
        core = Core(sync=True)
        sending, release = self.held_start(core)
        changes = self.make(core)
        self.assertEqual(changes.submit(ENROLL, LAMP_A)[0], 200)
        self.assertTrue(sending.wait(5))
        answers, threads = [], []
        for _ in range(6):
            thread = threading.Thread(target=lambda: answers.append(
                changes.owner_stop(lambda: core.set_sync(False))))
            thread.start()
            threads.append(thread)
        for _ in range(500):
            if len(answers) == 2:
                break
            threading.Event().wait(0.01)
        # Four handlers may wait; the others answer at once and may retry.
        self.assertEqual(answers, [(503, {"error": "sync command busy"})] * 2)
        release.set()
        for thread in threads:
            thread.join(5)
        self.assertEqual(sorted(answer[0] for answer in answers), [200] * 4 + [503] * 2)
        # One Stop for them all, sent after the Start that was on its way.
        self.assertEqual(core.sync_calls, [False, True, False])
        self.assertFalse(core.sync)

    def test_an_owner_stop_waits_for_a_start_only_until_its_deadline(self):
        core = Core(sync=True)
        sending, release = self.held_start(core)
        changes = self.make(core, command_wait=0.2)
        self.assertEqual(changes.submit(ENROLL, LAMP_A)[0], 200)
        self.assertTrue(sending.wait(5))
        self.assertEqual(changes.owner_stop(lambda: core.set_sync(False)),
                         (503, {"error": "sync command busy"}))
        release.set()
        self.settle(changes)
        # The Stop was not sent; the owner may send it again, and it is taken then.
        self.assertEqual(core.sync_calls, [False, True])
        self.assertEqual(changes.owner_stop(lambda: core.set_sync(False)), (200, {}))
        self.assertFalse(core.sync)

    def test_an_owner_stop_that_fails_answers_every_caller_with_its_error(self):
        core = Core(sync=False)
        changes = self.make(core)

        def stop():
            raise OSError("box")

        with self.assertRaises(OSError):
            changes.owner_stop(stop)
        self.assertEqual(changes.owner_stop(lambda: (200, {})), (200, {}))

    def test_an_owner_stop_keeps_sync_stopped_when_the_worker_is_ready_to_resume(self):
        core = Core(sync=True)
        changes = self.make(core)
        worker_waits, worker_took = threading.Event(), threading.Event()
        lock = threading.Lock()

        class GapLock:
            """The command lock; the worker takes it as soon as the owner lets go."""

            def acquire(self, *args, **kwargs):
                worker = threading.current_thread().name == "light-changes"
                if worker:
                    worker_waits.set()
                taken = lock.acquire(*args, **kwargs)
                if taken and worker:
                    worker_took.set()
                return taken

            def release(self):
                lock.release()
                if threading.current_thread().name != "light-changes":
                    worker_took.wait(0.3)

            def __enter__(self):
                self.acquire()

            def __exit__(self, *_):
                self.release()

        changes._command = GapLock()
        change = []
        submitter = threading.Thread(target=lambda: change.append(
            changes.submit(ENROLL, LAMP_A)))

        def stop():
            # While the owner's Stop is on its way, the worker sees the box syncing,
            # stops it for a change and is ready to resume when the Stop returns.
            submitter.start()
            self.assertTrue(worker_waits.wait(5))
            return core.set_sync(False)

        self.assertEqual(changes.owner_stop(stop), (200, {}))
        self.settle(changes)
        submitter.join(5)
        self.assertFalse(submitter.is_alive())
        self.assertEqual(change[0][0], 200)
        self.assertEqual(core.sync_calls, [False, False])
        self.assertFalse(core.sync)

    def test_an_ending_change_may_answer_with_another_answer(self):
        core = Core(sync=False)
        changes = self.make(core)
        refusal = (409, {"accepted": False, "reason": "layout_full"})
        self.assertEqual(changes.submit(ENROLL, LAMP_A, on_end=lambda *_: refusal), refusal)

    def test_an_owner_stop_before_the_resume_decision_starts_nothing(self):
        core = Core(sync=True)
        holder = []
        core.on_post = lambda *_: holder[0].owner_stop(lambda: (200, {}))
        changes = self.make(core)
        holder.append(changes)
        self.assertEqual(changes.submit(ENROLL, LAMP_A)[0], 200)
        self.settle(changes)
        self.assertEqual(core.sync_calls, [False])

    def test_a_change_starts_after_the_previous_one_ended(self):
        core = Core(sync=False)
        changes = self.make(core)
        order = []
        changes.submit(ENROLL, LAMP_A, on_end=lambda *_: order.append("A ended"))
        changes.submit(ENROLL, LAMP_B, on_start=lambda: order.append("B started"),
                       on_end=lambda *_: order.append("B ended"))
        self.assertEqual(order, ["A ended", "B started", "B ended"])

    def test_a_refusing_start_answers_without_a_post(self):
        core = Core(sync=True)
        changes = self.make(core)
        ended = []
        refusal = (409, {"accepted": False, "reason": "unknown_room"})
        self.assertEqual(changes.submit(ENROLL, LAMP_A, on_start=lambda: refusal,
                                        on_end=lambda *end: ended.append(end)), refusal)
        self.assertEqual(ended, [refusal])
        self.assertEqual((core.posts, core.sync_calls), ([], []))

    def hold_posts(self, core, seconds):
        """Each post waits ``seconds`` in real time; return the event set by the first."""
        posting = threading.Event()
        original = core.post

        def post(route, light_id):
            posting.set()
            threading.Event().wait(seconds)
            return original(route, light_id)

        core.post = post
        return posting

    def test_a_full_queue_refuses_at_once_and_ends_the_change(self):
        core = Core(sync=False)
        release = threading.Event()
        self.addCleanup(release.set)
        posting = threading.Event()
        original = core.post

        def post(route, light_id):
            posting.set()
            release.wait(10)
            return original(route, light_id)

        core.post = post
        changes = self.make(core)
        answers = []
        threads = [threading.Thread(target=lambda: answers.append(
            changes.submit(ENROLL, LAMP_A)))]
        threads[0].start()
        self.assertTrue(posting.wait(5))
        for _ in range(16):
            thread = threading.Thread(target=lambda: answers.append(
                changes.submit(ENROLL, LAMP_B)))
            thread.start()
            threads.append(thread)
        for _ in range(500):
            with changes._cond:
                if len(changes._queue) == 16:
                    break
            threading.Event().wait(0.01)
        started, ended = [], []
        self.assertEqual(changes.submit(REMOVE, LAMP_A, on_start=lambda: started.append(1),
                                        on_end=lambda *end: ended.append(end)),
                         (503, {"error": "light change queue full"}))
        self.assertEqual((started, ended), ([], [(503, {"error": "light change queue full"})]))
        release.set()
        for thread in threads:
            thread.join(5)
        self.assertEqual([status for status, _ in answers], [200] * 17)

    def test_a_queued_change_expires_on_its_own_deadline(self):
        # Each change runs shorter than the limit; the third waits longer than it.
        core = Core(sync=False)
        posting = self.hold_posts(core, 0.7)
        changes = self.make(core, stop_wait=0.25, ready_wait=0.25, post_wait=0.25,
                            margin=0.25)
        answers, started, ended = {}, [], []

        def submit(light_id, **callbacks):
            answers[light_id] = changes.submit(ENROLL, light_id, **callbacks)

        first = threading.Thread(target=submit, args=(LAMP_A,))
        first.start()
        self.assertTrue(posting.wait(5))
        second = threading.Thread(target=submit, args=(LAMP_B,))
        second.start()
        for _ in range(500):
            with changes._cond:
                if changes._queue:
                    break
            threading.Event().wait(0.01)
        third = "device-" + "c" * 32
        submit(third, on_start=lambda: started.append(1),
               on_end=lambda *end: ended.append(end))
        self.assertEqual(answers[third], (503, {"error": "light change not sent"}))
        self.assertEqual((started, ended), ([], [answers[third]]))
        first.join(5)
        second.join(5)
        threading.Event().wait(0.8)
        self.assertNotIn((ENROLL, third), core.posts)

    def test_an_owner_stop_during_the_pause_cancels_the_resume(self):
        core = Core(sync=True)
        holder = []
        core.on_post = lambda *_: holder[0].cancel_resume()
        changes = self.make(core)
        holder.append(changes)
        self.assertEqual(changes.submit(ENROLL, LAMP_A)[0], 200)
        self.settle(changes)
        self.assertEqual(core.sync_calls, [False])
        self.assertFalse(core.sync)
        self.assertEqual(changes.status(), {"sync_paused": False, "sync_resume_failed": False})

    def test_an_owner_stop_that_races_the_worker_stop_keeps_sync_stopped(self):
        core = Core(sync=True)
        holder = []
        box_stop = core.set_sync

        def set_sync(active):
            if not active and holder:
                # The owner's Stop reaches the server while the worker's own stop
                # request is still on its way to the box.
                holder[0].cancel_resume()
            return box_stop(active)

        core.set_sync = set_sync
        changes = self.make(core)
        holder.append(changes)
        self.assertEqual(changes.submit(ENROLL, LAMP_A)[0], 200)
        self.settle(changes)
        self.assertEqual(core.sync_calls, [False])
        self.assertFalse(core.sync)
        self.assertEqual(changes.status(), {"sync_paused": False, "sync_resume_failed": False})

    def test_sync_started_later_clears_a_failed_resume(self):
        core = Core(sync=True)
        core.resume_answer = (503, {})
        changes = self.make(core)
        changes.submit(ENROLL, LAMP_A)
        self.settle(changes)
        self.assertTrue(changes.status()["sync_resume_failed"])
        changes.sync_started()
        self.assertEqual(changes.status(), {"sync_paused": False, "sync_resume_failed": False})

    def test_a_box_that_syncs_again_clears_a_failed_resume(self):
        core = Core(sync=True)
        core.resume_answer = (503, {})
        changes = self.make(core)
        changes.submit(ENROLL, LAMP_A)
        self.settle(changes)
        self.assertTrue(changes.status()["sync_resume_failed"])
        core.sync = True
        self.assertEqual(changes.status(), {"sync_paused": False, "sync_resume_failed": False})

    def test_a_post_and_a_log_that_raise_still_answer_and_keep_the_worker(self):
        core = Core(sync=False)
        failing = [True]
        original = core.post

        def post(route, light_id):
            if failing.pop() if failing else False:
                raise RuntimeError("adapter")
            return original(route, light_id)

        def log(*_):
            raise RuntimeError("log")

        core.post = post
        changes = self.make(core, log=log)
        self.assertEqual(changes.submit(ENROLL, LAMP_A), (503, {"error": "adapter unavailable"}))
        self.assertEqual(changes.submit(ENROLL, LAMP_B)[0], 200)

    def test_a_finished_change_ends_before_its_request_answers(self):
        core = Core(sync=False)
        changes = self.make(core)
        ended = []
        answer = changes.submit(ENROLL, LAMP_A, on_end=lambda *end: ended.append(end))
        self.assertEqual(ended, [answer])

    def test_a_hung_change_ends_with_its_real_answer_and_the_dropped_one_as_not_sent(self):
        core = Core(sync=False)
        release = threading.Event()
        self.addCleanup(release.set)
        posting = threading.Event()

        def post(route, light_id):
            posting.set()
            release.wait(10)
            return 409, {"accepted": False, "reason": "unavailable"}

        core.post = post
        changes = self.make(core, stop_wait=0.01, ready_wait=0.01, post_wait=0.01,
                            margin=0.1)
        ended = {LAMP_A: [], LAMP_B: []}
        answers = []
        first = threading.Thread(target=lambda: answers.append(changes.submit(
            ENROLL, LAMP_A, on_end=lambda *end: ended[LAMP_A].append(end))))
        first.start()
        self.assertTrue(posting.wait(5))
        second = changes.submit(ENROLL, LAMP_B, on_end=lambda *end: ended[LAMP_B].append(end))
        first.join(5)
        self.assertEqual(answers, [(503, {"error": "light change timed out"})])
        self.assertEqual(second, (503, {"error": "light change not sent"}))
        self.assertEqual(ended, {LAMP_A: [], LAMP_B: [second]},
                         "the running change has not ended yet")
        release.set()
        for _ in range(100):
            if ended[LAMP_A]:
                break
            threading.Event().wait(0.01)
        threading.Event().wait(0.05)
        self.assertEqual(ended[LAMP_A], [(409, {"accepted": False, "reason": "unavailable"})])
        self.assertEqual(ended[LAMP_B], [second], "ended once")

    def test_a_hung_change_answers_timed_out_and_drops_the_one_behind_it(self):
        core = Core(sync=False)
        release = threading.Event()
        self.addCleanup(release.set)
        posting = threading.Event()

        def post(route, light_id):
            posting.set()
            release.wait(10)
            core.posts.append(light_id)
            return 200, {"accepted": True}

        core.post = post
        changes = self.make(core, stop_wait=0.01, ready_wait=0.01, post_wait=0.01,
                            margin=0.1)
        answers = []
        first = threading.Thread(target=lambda: answers.append(changes.submit(ENROLL, LAMP_A)))
        first.start()
        self.assertTrue(posting.wait(5))
        second = changes.submit(ENROLL, LAMP_B)
        first.join(5)
        self.assertEqual((answers, second), ([(503, {"error": "light change timed out"})],
                                             (503, {"error": "light change not sent"})))
        release.set()
        for _ in range(100):
            if core.posts:
                break
            threading.Event().wait(0.01)
        threading.Event().wait(0.05)
        self.assertEqual(core.posts, [LAMP_A])


if __name__ == "__main__":
    unittest.main()
