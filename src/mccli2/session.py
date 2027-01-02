"""Session state and connection lifecycle."""
import asyncio
import contextlib
import sys

from . import kernel
from .helpers.errors import CmdError, ERR_NO_CONNECTION
from .helpers.jobs import Job, current_job
from .helpers.json_tools import to_dict

class MeshSession:
    def __init__(self):
        self.connections = {}
        self.connecting = set()         # names and targets of the connects under way
        self.tasks = set()
        self.preset_scopes = {}   # name (lower case) -> scope, of channels and contacts of the next companions
        self.preset_mutes = set()   # names (lower case) of the channels and contacts muted on the next companions
        self.hide = lambda mc, event: False   # whether a frontend keeps this event for later rather than show it
        self.show_kept = lambda mc=None, source=None: None   # show what was kept and is not to be shown any more
        self.kept_counts = lambda mc: {}   # {chat key: number of messages kept} of `mc`
        self.prompt = None   # (script, function) of the prompt chosen with set_prompt, None for the default one
        self.reset_scope_on_connect = False   # drop the scope left on a companion by whoever used it before
        self.sync_on_connect = False
        self.auto_message_fetching = False   # fetch messages as soon as a companion has some: for a frontend someone is reading
        self.attached = {}                  # (connection, type of event) -> subscription made by attach_event
        self.jobs = {}                      # id -> Job: the commands and groups under way
        self.last_job = 0
        self.scanned = []               # last scan: the Targets it found
        self.scanned_kinds = set()      # kinds of target a scan has been made of
        self.auto_update_contacts = False   # read the contacts again when nodes advertise or their path changes
        self.select = None              # async (title, text, [(value, label)]) -> selected value, None if none
        self.startup_scan = False       # let the frontend scan before connecting the requested devices
        self.on_connected = lambda name: None   # a connect command made this connection
        self.on_disconnected = lambda names: None   # these connections are gone
        self.preload_contacts = False   # load contacts right after connecting
        self.display = lambda event: print(event)               # events coming from the nodes
        self.display_result = lambda res: self.display(res)     # results of commands

    def spawn(self, coro):
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    def add_connection(self, con, name, lock=None):
        self.connections[name] = (con, lock or asyncio.Lock())

    async def run_job(self, body, label, conn=None, ends_with_conn=False):
        """Runs `body()` as a job; CmdError if the job itself is cancelled, CancelledError if the caller is."""
        self.last_job += 1
        job = self.jobs[self.last_job] = Job(self.last_job, label, conn, current_job.get(), ends_with_conn)
        async def inside():
            current_job.set(job)
            return await body()
        job.task = asyncio.create_task(inside())
        try:
            await asyncio.wait([job.task])   # does not raise when the job is cancelled
        except asyncio.CancelledError:       # the caller is: so is the job
            job.cancel()
            await asyncio.wait([job.task])
            raise
        finally:
            del self.jobs[job.id]
        if job.task.cancelled():
            raise CmdError(job.reason or "killed")
        return job.task.result()

    def get(self, name):
        """(connection, lock) of connection `name`."""
        if name not in self.connections:
            raise CmdError(f"No connection {name!r}" if name else "No connection", ERR_NO_CONNECTION)
        return self.connections[name]

    def find_command(self, conn, name):
        """The command `name` for `conn`, or a session command available everywhere."""
        command = kernel.COMMANDS.get((self.context(conn), name))
        if command is None and conn is not None:
            root = kernel.COMMANDS.get((None, name))
            command = root if root and root.everywhere else None
        return command

    def scanned_devices(self, kind=None):
        """What the last scan found, as (text, hint, aliases)."""
        found = [target for target in self.scanned if kind in (None, target.kind)]
        names = [target.name for target in found if target.name]
        result = []
        for target in found:
            if target.name and names.count(target.name) == 1:
                result.append((target.name, f"{target.kind} {target.address}",
                               ((target.address, f"{target.kind} {target.name}"),)))
            else:
                result.append((target.address, f"{target.kind} {target.name or ''}".strip()))
        return result

    def context(self, conn=None):
        """The command context of `conn`; `None` for session commands."""
        return None if conn is None else type(self.get(conn)[0])

    def fallback_cmd(self, conn):
        return kernel.FALLBACKS.get(self.context(conn)) if conn else None

    async def disconnect(self, name):
        """Remove connection `name` and nodes reached through it."""
        self.get(name)
        names = [name] + [n for n, (c, _) in self.connections.items() if getattr(c, "gateway", None) == name]
        removed = [self.connections.pop(n)[0] for n in names]
        self.attached = {key: sub for key, sub in self.attached.items() if key[0] not in names}
        for job in list(self.jobs.values()):
            if job.ends_with_conn and job.conn in names:
                job.cancel("disconnected")
        self.on_disconnected(names)
        for con in removed:
            try:
                await con.disconnect()
            except Exception as e:   # the others must still be disconnected
                print(f"disconnect failed: {e}", file=sys.stderr)
        return names

    async def lost(self, name, con, reason):
        """Handle a connection lost without an explicit disconnect."""
        if self.connections.get(name, (None,))[0] is not con:
            return
        names = await self.disconnect(name)
        self.emit({"event": "disconnected", "reason": reason, "closed": names}, name)

    def name_of(self, con):
        """The name of the connection whose object is `con`."""
        return next(n for n, (c, _) in self.connections.items() if c is con)

    def emit(self, event, source="-"):
        """Pass an event from a node to the frontend."""
        self.display({**to_dict(event), "source": source})

    def emitter(self):
        """The result emitter for the current command sink."""
        return kernel.sink.get() or self.display_result

    def emit_result(self, res):
        if res is not None:
            return self.emitter()(res)   # False: nobody reads any more

    async def shutdown(self):
        for task in self.tasks:
            task.cancel()
        for mc, _ in list(self.connections.values()):
            try:
                await mc.disconnect()
            except Exception as e:   # the others must still be disconnected
                print(f"disconnect failed: {e}", file=sys.stderr)