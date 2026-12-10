"""Run light enrollments and removals one by one and pause Sync around them.

The adapter refuses a change while Sync frames drive the lamps and restarts after
an accepted one. One worker thread owns the whole sequence, so it finishes even
when the page that asked has closed: it stops Sync, sends each change once the
core is ready, and starts Sync again only after the core shows every change.

Only a Sync that the Sync Box itself reports, and that the box stopped when asked,
is started again: anything else that drives the lamps (an adapter still releasing
them) is waited out, never started.

A change is never sent while the Sync Box keeps syncing: when Sync does not stop in
time, the change is refused ("sync_active"). An automatic Start and the owner's Stop
are sent one after the other, so the owner's Stop always wins. Owner Stops that
arrive together share one Stop; only a few requests wait for it, each until a
deadline, and the others are told to try again ("sync command busy").

The queue holds a bounded number of waiting changes; one more is refused at once
("queue full"). Each change has a deadline from its submission: a change still queued
then never runs ("not sent"); one already running may still finish ("timed out").
A change prepares through its ``on_start`` callback only when the worker takes it,
after the change before it ended, and ends exactly once, with its real final answer,
through its ``on_end`` callback.
"""

import threading
import time

UNAVAILABLE = (503, {"error": "adapter unavailable"})
TIMED_OUT = (503, {"error": "light change timed out"})
NOT_SENT = (503, {"error": "light change not sent"})
QUEUE_FULL = (503, {"error": "light change queue full"})
SYNC_ACTIVE = (409, {"accepted": False, "reason": "sync_active"})
COMMAND_BUSY = (503, {"error": "sync command busy"})


class _Stop:
    """One owner Stop that every owner Stop arriving before it ends shares."""

    def __init__(self):
        self.result = None
        self.error = None
        self.done = threading.Event()


class _Job:
    def __init__(self, route, light_id, on_start, on_end, deadline):
        self.route = route
        self.light_id = light_id
        self.on_start = on_start
        self.on_end = on_end
        # Real time (time.monotonic) by which the request stops waiting for it.
        self.deadline = deadline
        self.answer = None
        # Set under the condition lock when the worker takes it.
        self.started = False
        self.done = threading.Event()

    def finish(self, answer):
        self.answer = answer
        self.done.set()


class LightChanges:
    def __init__(self, post, sync_active, set_sync, lights, *, box_syncing,
                 clock=time.monotonic, sleep=time.sleep, quiet=3.0, stop_wait=20.0,
                 ready_wait=90.0, poll=1.0, post_wait=10.0, margin=30.0, queue_limit=16,
                 stop_waiters=4, command_wait=30.0, log=print):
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
        self._queue_limit = queue_limit
        self._log = log
        self._cond = threading.Condition()
        # Held while the worker decides on and sends an automatic Start, and while the
        # owner's Stop is sent: the Stop never lands before a Start still on its way.
        self._command = threading.Lock()
        # The owner Stop on its way, the requests waiting for it and their limits.
        self._stop = None
        self._stop_waiting = 0
        self._stop_waiters = stop_waiters
        self._command_wait = command_wait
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

    def owner_stop(self, stop):
        """Send the owner's Stop through ``stop()`` and return its answer (or raise its
        error): Sync stays stopped after the changes. It waits for an automatic Start
        on its way, so the box ends stopped. The resume is cancelled again once the box
        answered, so a worker stop that looked at the box before this Stop reached it
        resumes nothing.

        Stops that arrive before one ends share it: one Stop reaches the box. At most
        ``stop_waiters`` requests wait for it, each for ``command_wait`` seconds;
        COMMAND_BUSY answers the others at once, and a request whose wait ran out. Its
        resume is cancelled even then, and a Stop that waited too long is not sent."""
        deadline = time.monotonic() + self._command_wait
        with self._cond:
            self._cancels += 1
            self._resume_intent = False
            if self._stop_waiting >= self._stop_waiters:
                return COMMAND_BUSY
            self._stop_waiting += 1
            command, send = self._stop, self._stop is None
            if send:
                command = self._stop = _Stop()
        try:
            if send:
                self._send_stop(command, stop, deadline)
            elif not command.done.wait(max(0.0, deadline - time.monotonic())):
                return COMMAND_BUSY
            if command.error is not None:
                raise command.error
            return command.result
        finally:
            with self._cond:
                self._stop_waiting -= 1

    def _send_stop(self, command, stop, deadline):
        """Send the shared Stop once no automatic Start is on its way."""
        try:
            if not self._command.acquire(timeout=max(0.0, deadline - time.monotonic())):
                command.result = COMMAND_BUSY
                return
            try:
                with self._cond:
                    # Stops that arrive from now on send their own: this one may have
                    # reached the box before them.
                    self._stop = None
                command.result = stop()
            except Exception as error:
                command.error = error
            finally:
                # Before the worker can take the lock: a resume it planned while this
                # Stop was on its way is cancelled when it reads it.
                self.cancel_resume()
                self._command.release()
        finally:
            with self._cond:
                if self._stop is command:
                    self._stop = None
            command.done.set()

    def submit(self, route, light_id, on_start=None, on_end=None):
        """Queue a change and wait for its answer: what `post` returned for it,
        QUEUE_FULL at once when the queue is full, or 503 when its deadline (the time
        one change may take, from now) passes: NOT_SENT when the change is still
        queued (it never runs), TIMED_OUT when it is running (it may still finish).

        ``on_start()`` runs in the worker when it takes the change, after the change
        before it ended; it returns None to go on or an answer that ends the change
        unsent. ``on_end(status, answer)`` runs once when the change ends, with its real
        final answer: before this call returns when it ends in time, later from the
        worker when it ran past its deadline. It may return another (status, answer)
        for the request to answer with."""
        job = _Job(route, light_id, on_start, on_end, time.monotonic() + self._limit)
        with self._cond:
            running = self._thread is not None and not self._stopping
            full = running and len(self._queue) >= self._queue_limit
            if running and not full:
                self._queue.append(job)
                self._cond.notify_all()
        if not running or full:
            answer = UNAVAILABLE if not running else QUEUE_FULL
            if full:
                self._say(f"light change {route} refused: queue full")
            self._end(job, answer)
            return answer
        step = min(1.0, max(self._limit / 10, 0.01))
        while not job.done.wait(step):
            with self._cond:
                if job.done.is_set():
                    break
                # A job is either queued or taken by the worker.
                queued = not job.started
                thread = self._thread
                stuck = (time.monotonic() > job.deadline
                         or queued and (thread is None or not thread.is_alive()))
                if stuck and queued:
                    if job not in self._queue:
                        # The worker (or stop) took it to end it: wait for that answer.
                        continue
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
        """The change ended: run its callback, then answer a request still waiting,
        with the answer the callback returned instead, if any."""
        if job.on_end is not None:
            replaced = self._call(job.on_end, None, *answer)
            if isinstance(replaced, tuple) and len(replaced) == 2:
                answer = replaced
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
            self._resume()
            return True
        answer = UNAVAILABLE
        try:
            # The change prepares only now, after the change before it ended.
            refusal = job.on_start() if job.on_start is not None else None
            answer = refusal if refusal is not None else self._execute(job)
        except Exception as error:
            self._say(f"light change failed: {type(error).__name__}")
        finally:
            self._idle_since = self._clock()
            self._end(job, answer)
        return True

    def _next(self):
        """The next job, True when the queue stayed quiet long enough to resume Sync,
        None when stopping."""
        while True:
            expired = None
            with self._cond:
                if self._stopping:
                    return None
                if self._queue:
                    # Taken under the same lock that a timed-out request checks.
                    job = self._queue.pop(0)
                    if time.monotonic() <= job.deadline:
                        job.started = True
                        return job
                    expired = job
                elif not self._paused:
                    self._cond.wait()
                    continue
                else:
                    remaining = self._quiet - (self._clock() - self._idle_since)
                    if remaining <= 0:
                        return True
            if expired is not None:
                # Its request gave up already: it never runs.
                self._say(f"light change {expired.route} not sent")
                self._end(expired, NOT_SENT)
                continue
            self._sleep(min(self._poll, remaining))

    def _pause(self, force=False):
        """Before a change: when Sync drives the lamps (or the adapter said it does),
        stop a Sync Box that reports syncing, then wait until nothing drives them. Only
        a stop the box answered with 200 is a pause to resume afterwards, and only when
        the owner did not stop Sync while this stop was on its way.

        Return whether nothing drives the lamps any more."""
        if not (force or self._call(self._sync_active, False)):
            return True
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
        return self._wait(lambda: not self._call(self._sync_active, False),
                          self._clock() + self._stop_wait)

    def _execute(self, job):
        deadline = self._clock() + self._ready_wait
        while True:
            if not self._wait(lambda: self._call(self._lights, None) is not None, deadline):
                self._say("light change: adapter not ready")
                return UNAVAILABLE
            # Sync may have started since the last look, or while the core was away.
            if not self._pause():
                self._say(f"light change {job.route}: Sync did not stop")
                return SYNC_ACTIVE
            try:
                status, answer = self._post(job.route, job.light_id)
            except Exception as error:
                self._say(f"light change post failed: {type(error).__name__}")
                return UNAVAILABLE
            reason = answer.get("reason") if status == 409 and isinstance(answer, dict) else None
            if reason not in ("restarting", "sync_active") or self._clock() >= deadline:
                break
            if reason == "sync_active" and not self._pause(force=True):
                self._say(f"light change {job.route}: Sync did not stop")
                return SYNC_ACTIVE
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
            ready = self._wait(lambda: self._queued() or shown(),
                               self._clock() + self._ready_wait)
            if self._queued():
                release = False
                return
            # The owner's Stop either cancels this Start before it is decided, or is
            # sent after it (see owner_stop).
            with self._command:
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

    def _wait(self, condition, deadline):
        """Poll until ``condition()`` holds (True) or the clock reaches ``deadline``
        (False)."""
        while True:
            if condition():
                return True
            if self._clock() >= deadline:
                return False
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
