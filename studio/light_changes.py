"""Run light enrollments and removals one by one and pause Sync around them.

The adapter refuses a change while Sync frames drive the lamps and restarts after
an accepted one. One worker thread owns the whole sequence, so it finishes even
when the page that asked has closed: it stops Sync, sends each change once the
core is ready, and starts Sync again only after the core shows every change.

Only a Sync that the Sync Box itself reports, and that the box stopped when asked,
is started again: anything else that drives the lamps (an adapter still releasing
them) is waited out, never started.

A request gives up on a change that takes too long. A change still queued then never
runs ("not sent"); one already running may still finish ("timed out"). Each change
ends exactly once, with its real final answer, through its ``on_end`` callback.
"""

import threading
import time

UNAVAILABLE = (503, {"error": "adapter unavailable"})
TIMED_OUT = (503, {"error": "light change timed out"})
NOT_SENT = (503, {"error": "light change not sent"})


class _Job:
    def __init__(self, route, light_id, on_end):
        self.route = route
        self.light_id = light_id
        self.on_end = on_end
        self.answer = None
        self.started = None
        self.done = threading.Event()

    def finish(self, answer):
        self.answer = answer
        self.done.set()


class LightChanges:
    def __init__(self, post, sync_active, set_sync, lights, *, box_syncing,
                 clock=time.monotonic, sleep=time.sleep, quiet=3.0, stop_wait=20.0,
                 ready_wait=90.0, poll=1.0, post_wait=10.0, margin=30.0, log=print):
        self._post = post
        self._sync_active = sync_active
        self._box_syncing = box_syncing
        self._set_sync = set_sync
        self._lights = lights
        self._clock = clock
        self._sleep = sleep
        self._quiet = quiet
        self._stop_wait = stop_wait
        self._ready_wait = ready_wait
        self._poll = poll
        # How long one change may take before its request gives up (real time).
        self._limit = stop_wait + ready_wait + post_wait + margin
        self._log = log
        self._cond = threading.Condition()
        self._queue = []
        self._thread = None
        self._stopping = False
        self._paused = False
        self._resume_intent = False
        # Counts owner stops: a worker stop that an owner stop overtook resumes nothing.
        self._cancels = 0
        self._resume_failed = False
        self._expected = {}
        self._idle_since = None
        self._busy_since = None

    def start(self):
        with self._cond:
            if self._thread is not None:
                return
            self._stopping = False
            self._thread = threading.Thread(target=self._run, name="light-changes", daemon=True)
            self._thread.start()

    def stop(self):
        with self._cond:
            self._stopping = True
            thread = self._thread
            self._cond.notify_all()
        if thread is not None:
            thread.join(5)
        with self._cond:
            pending, self._queue = self._queue, []
            self._thread = None
        for job in pending:
            self._end(job, UNAVAILABLE)

    def status(self):
        with self._cond:
            failed = self._resume_failed
        # A Sync the box runs again (started elsewhere) is no failure to report any more.
        if failed and self._call(self._box_syncing, False) is True:
            self.sync_started()
        with self._cond:
            return {"sync_paused": self._paused, "sync_resume_failed": self._resume_failed}

    def sync_started(self):
        """Sync was started (through Light Studio or seen on the box): a resume that
        failed earlier is no longer news."""
        with self._cond:
            if not self._paused:
                self._resume_failed = False

    def cancel_resume(self):
        """The owner stopped Sync during a pause: it stays stopped after the changes."""
        with self._cond:
            self._cancels += 1
            self._resume_intent = False

    def submit(self, route, light_id, on_end=None):
        """Queue a change and wait for its answer: what `post` returned for it, or 503
        when the worker is stuck past the time one change may take: NOT_SENT when the
        change was still queued (it never runs), TIMED_OUT when it is running (it may
        still finish).

        ``on_end(status, answer)`` runs once when the change ends, with its real final
        answer: before this call returns when it ends in time, later from the worker
        when it ran past the limit."""
        job = _Job(route, light_id, on_end)
        with self._cond:
            running = self._thread is not None and not self._stopping
            if running:
                self._queue.append(job)
                self._cond.notify_all()
        if not running:
            self._end(job, UNAVAILABLE)
            return UNAVAILABLE
        step = min(1.0, max(self._limit / 10, 0.01))
        while not job.done.wait(step):
            with self._cond:
                if job.done.is_set():
                    break
                now = time.monotonic()
                # A job is either queued (started is None) or taken by the worker.
                queued = job.started is None
                if not queued:
                    stuck = now - job.started > self._limit
                else:
                    thread = self._thread
                    stuck = (thread is None or not thread.is_alive()
                             or self._busy_since is not None
                             and now - self._busy_since > self._limit)
                if stuck and queued:
                    self._queue.remove(job)
            if stuck and queued:
                self._say(f"light change {route} not sent")
                self._end(job, NOT_SENT)
                return NOT_SENT
            if stuck:
                self._say(f"light change {route} timed out")
                return TIMED_OUT
        return job.answer

    def _end(self, job, answer):
        """The change ended: run its callback, then answer a request still waiting."""
        if job.on_end is not None:
            self._call(job.on_end, None, *answer)
        job.finish(answer)

    def _run(self):
        while True:
            try:
                if not self._step():
                    return
            except Exception as error:
                self._say(f"light change worker: {type(error).__name__}")
                self._call(self._sleep, None, self._poll)

    def _step(self):
        """Run the next job or resume Sync; False when stopping."""
        job = self._next()
        if job is None:
            return False
        if job is True:
            with self._cond:
                self._busy_since = time.monotonic()
            try:
                self._resume()
            finally:
                with self._cond:
                    self._busy_since = None
            return True
        answer = UNAVAILABLE
        try:
            answer = self._execute(job)
        except Exception as error:
            self._say(f"light change failed: {type(error).__name__}")
        finally:
            with self._cond:
                self._busy_since = None
            self._idle_since = self._clock()
            self._end(job, answer)
        return True

    def _next(self):
        """The next job, True when the queue stayed quiet long enough to resume Sync,
        None when stopping."""
        while True:
            with self._cond:
                if self._stopping:
                    return None
                if self._queue:
                    # Taken under the same lock that a timed-out request checks.
                    job = self._queue.pop(0)
                    job.started = self._busy_since = time.monotonic()
                    return job
                if not self._paused:
                    self._cond.wait()
                    continue
                remaining = self._quiet - (self._clock() - self._idle_since)
                if remaining <= 0:
                    return True
            self._sleep(min(self._poll, remaining))

    def _pause(self, force=False):
        """Before a change: when Sync drives the lamps (or the adapter said it does),
        stop a Sync Box that reports syncing, then wait until nothing drives them. Only
        a stop the box answered with 200 is a pause to resume afterwards, and only when
        the owner did not stop Sync while this stop was on its way."""
        if not (force or self._call(self._sync_active, False)):
            return
        with self._cond:
            cancels = self._cancels
        if self._call(self._box_syncing, False) is True:
            answer = self._call(self._set_sync, None, False)
            if isinstance(answer, tuple) and answer and answer[0] == 200:
                with self._cond:
                    if not self._paused:
                        self._paused = True
                        self._resume_failed = False
                        self._expected = {}
                    if self._cancels == cancels:
                        self._resume_intent = True
        self._wait(lambda: not self._call(self._sync_active, False), self._stop_wait)

    def _execute(self, job):
        deadline = self._clock() + self._ready_wait
        while True:
            if self._wait_ready(deadline) is None:
                self._say("light change: adapter not ready")
                return UNAVAILABLE
            # Sync may have started since the last look, or while the core was away.
            self._pause()
            try:
                status, answer = self._post(job.route, job.light_id)
            except Exception as error:
                self._say(f"light change post failed: {type(error).__name__}")
                return UNAVAILABLE
            reason = answer.get("reason") if status == 409 and isinstance(answer, dict) else None
            if reason not in ("restarting", "sync_active") or self._clock() >= deadline:
                break
            if reason == "sync_active":
                self._pause(force=True)
            self._sleep(self._poll)
        self._say(f"light change {job.route} answered {status}")
        if (self._paused and status == 200 and isinstance(answer, dict)
                and answer.get("accepted") is True):
            answered = answer.get("id")
            self._expected[answered if isinstance(answered, str) else job.light_id] = (
                job.route.endswith("/enroll"))
        return status, answer

    def _queued(self):
        with self._cond:
            return bool(self._queue)

    def _resume(self):
        """End the pause once the core shows every change; start Sync again only when
        this pause stopped it and the owner did not stop it meanwhile."""
        expected = dict(self._expected)

        def shown():
            lights = self._call(self._lights, None)
            return lights is not None and all((light in lights) == present
                                              for light, present in expected.items())

        release, failed = True, False
        try:
            # A change that arrives meanwhile keeps the pause: it runs first.
            ready = self._wait(lambda: self._queued() or shown(), self._ready_wait)
            if self._queued():
                release = False
                return
            with self._cond:
                failed = self._resume_intent
            if failed and ready:
                answer = self._call(self._set_sync, None, True)
                failed = not (isinstance(answer, tuple) and answer[0] == 200)
            if failed:
                self._say("Sync did not resume after the light change")
        finally:
            if release:
                with self._cond:
                    self._paused = False
                    self._resume_intent = False
                    self._resume_failed = failed
                self._expected = {}

    def _wait(self, condition, limit):
        deadline = self._clock() + limit
        while True:
            if condition():
                return True
            if self._clock() >= deadline:
                return False
            self._sleep(self._poll)

    def _wait_ready(self, deadline):
        while True:
            lights = self._call(self._lights, None)
            if lights is not None:
                return lights
            if self._clock() >= deadline:
                return None
            self._sleep(self._poll)

    def _call(self, function, fallback, *args):
        try:
            return function(*args)
        except Exception as error:
            self._say(f"light change helper failed: {type(error).__name__}")
            return fallback

    def _say(self, message):
        """Log without letting a failing log stop the worker."""
        try:
            self._log(message)
        except Exception:
            pass
