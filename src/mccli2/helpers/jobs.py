"""What a job is, and what the code it runs tells about itself. The session runs and keeps them."""
import contextlib
import contextvars

current_job = contextvars.ContextVar("job", default=None)   # the job the current task runs in

class Job:
    """A command or a group (seq, par) under way, in a task of its own so it can be killed."""
    def __init__(self, id, label, conn, parent, ends_with_conn=False):
        self.id, self.label, self.conn, self.parent = id, label, conn, parent
        self.ends_with_conn = ends_with_conn   # cancelled when its connection goes away
        self.state = "running"                 # or "waiting <on what>"
        self.task = None
        self.reason = None                     # why it was cancelled

    def cancel(self, reason="killed"):
        if self.reason is None:   # once: a second time would interrupt its cleanup
            self.reason = reason
            self.task.cancel()

@contextlib.contextmanager
def waiting(on):
    """Tells that the current job is waiting for `on` (lock, timer, event, reply...)."""
    job = current_job.get()
    if job is None:
        yield
        return
    before, job.state = job.state, f"waiting {on}"
    try:
        yield
    finally:
        job.state = before

@contextlib.asynccontextmanager
async def locked(lock):
    """`async with lock`, showing in jobs while queued for it."""
    with waiting("lock"):
        await lock.acquire()
    try:
        yield
    finally:
        lock.release()
