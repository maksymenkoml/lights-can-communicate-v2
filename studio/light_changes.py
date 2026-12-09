"""Run light enrollments and removals one by one and pause Sync around them.

The adapter refuses a change while Sync frames drive the lamps and restarts after
an accepted one. One worker thread owns the whole sequence, so it finishes even
when the page that asked has closed: it stops Sync, sends each change once the
core is ready, and starts Sync again only after the core shows every change.
"""

import threading
import time

UNAVAILABLE = (503, {"error": "adapter unavailable"})


class _Job:
    def __init__(self, route, light_id):
        self.route = route
        self.light_id = light_id
        self.answer = None
        self.done = threading.Event()

    def finish(self, answer):
        self.answer = answer
        self.done.set()


class LightChanges:
    def __init__(self, post, sync_active, set_sync, lights, *, clock=time.monotonic,
                 sleep=time.sleep, quiet=3.0, stop_wait=20.0, ready_wait=90.0, poll=1.0,
                 log=print):
        self._post = post
        self._sync_active = sync_active
        self._set_sync = set_sync
        self._lights = lights
        self._clock = clock
        self._sleep = sleep
        self._quiet = quiet
        self._stop_wait = stop_wait
        self._ready_wait = ready_wait
        self._poll = poll
        self._log = log
        self._cond = threading.Condition()
        self._queue = []
        self._thread = None
        self._stopping = False
        self._paused = False
        self._resume_failed = False
        self._expected = {}
        self._idle_since = None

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
            job.finish(UNAVAILABLE)

    def status(self):
        with self._cond:
            return {"sync_paused": self._paused, "sync_resume_failed": self._resume_failed}

    def submit(self, route, light_id):
        """Queue a change and wait for its answer: what `post` returned for it."""
        job = _Job(route, light_id)
        with self._cond:
            if self._thread is None or self._stopping:
                return UNAVAILABLE
            self._queue.append(job)
            self._cond.notify_all()
        job.done.wait()
        return job.answer

    def _run(self):
        while True:
            job = self._next()
            if job is None:
                return
            if job is True:
                self._resume()
                continue
            try:
                answer = self._execute(job)
            except Exception as error:
                self._log(f"light change failed: {type(error).__name__}")
                answer = UNAVAILABLE
            self._idle_since = self._clock()
            job.finish(answer)

    def _next(self):
        """The next job, True when the queue stayed quiet long enough to resume Sync,
        None when stopping."""
        while True:
            with self._cond:
                if self._stopping:
                    return None
                if self._queue:
                    return self._queue.pop(0)
                if not self._paused:
                    self._cond.wait()
                    continue
                remaining = self._quiet - (self._clock() - self._idle_since)
                if remaining <= 0:
                    return True
            self._sleep(min(self._poll, remaining))

    def _pause(self, force=False):
        """Stop Sync when it drives the lamps (or the adapter said it does)."""
        if not (force or self._call(self._sync_active, False)):
            return
        with self._cond:
            if not self._paused:
                self._paused = True
                self._resume_failed = False
                self._expected = {}
        self._call(self._set_sync, None, False)
        self._wait(lambda: not self._call(self._sync_active, False), self._stop_wait)

    def _execute(self, job):
        deadline = self._clock() + self._ready_wait
        while True:
            if self._wait_ready(deadline) is None:
                self._log("light change: adapter not ready")
                return UNAVAILABLE
            # Sync may have started since the last look, or while the core was away.
            self._pause()
            try:
                status, answer = self._post(job.route, job.light_id)
            except Exception as error:
                self._log(f"light change post failed: {type(error).__name__}")
                return UNAVAILABLE
            reason = answer.get("reason") if status == 409 and isinstance(answer, dict) else None
            if reason not in ("restarting", "sync_active") or self._clock() >= deadline:
                break
            if reason == "sync_active":
                self._pause(force=not self._paused)
            self._sleep(self._poll)
        self._log(f"light change {job.route} answered {status}")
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
        expected = dict(self._expected)

        def shown():
            lights = self._call(self._lights, None)
            return lights is not None and all((light in lights) == present
                                              for light, present in expected.items())

        # A change that arrives meanwhile keeps the pause: it runs first.
        ready = self._wait(lambda: self._queued() or shown(), self._ready_wait)
        if self._queued():
            return
        failed = True
        if ready:
            answer = self._call(self._set_sync, None, True)
            failed = not (isinstance(answer, tuple) and answer[0] == 200)
        if failed:
            self._log("Sync did not resume after the light change")
        with self._cond:
            self._paused = False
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
            self._log(f"light change helper failed: {type(error).__name__}")
            return fallback
