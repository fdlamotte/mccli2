"""Commands operating on the current session."""
import asyncio

from prompt_toolkit import PromptSession
from prompt_toolkit.patch_stdout import patch_stdout

from ..helpers import helpdoc
from ..helpers.errors import CmdError, ERR_USAGE
from ..helpers.duration import parse_duration
from .base import command
from ..helpers.jobs import waiting

@command(session=True, everywhere=True)
async def echo(sess, text):
    """Echo text."""
    return {"text": text}

@command(session=True, everywhere=True, shown=("duration",))
async def sleep(sess, duration=1):
    """Wait for a duration.

    duration: seconds, or a number followed by s, m, h, or d
    """
    with waiting("timer"):
        await asyncio.sleep(parse_duration(duration, default_unit="s"))

@command(session=True, everywhere=True, job=False)
async def jobs(sess):
    """List the commands under way, with the groups they belong to."""
    def path(job):
        return (path(job.parent) if job.parent else []) + [job.id]
    return {"jobs": [{"id": job.id, "parent": job.parent.id if job.parent else None, "depth": len(path(job)) - 1,
                      "conn": job.conn, "cmd": job.label, "state": job.state}
                     for job in sorted(sess.jobs.values(), key=path)]}

@command(session=True, everywhere=True, job=False,
         complete={"job": lambda ctx: [(str(i), j.label) for i, j in ctx.sess.jobs.items()]})
async def kill(sess, job):
    """Cancel a command, or a group with all it holds.

    job: its id, as listed by jobs
    """
    found = next((j for i, j in sess.jobs.items() if str(i) == str(job)), None)
    if found is None:
        raise CmdError(f"No job {job}", ERR_USAGE)
    found.cancel()
    return {"status": "ok"}

@command(session=True, everywhere=True)
async def wait_key(sess):
    """Wait until Enter is pressed."""
    try:
        with patch_stdout(raw=True):
            await PromptSession().prompt_async("Press Enter to continue ...")
    except (EOFError, KeyboardInterrupt):
        return {"wait_key": "interrupted"}

@command(session=True, everywhere=True, name="help", conn_param="of",
         complete={"name": helpdoc.command_names, "of": lambda ctx: list(ctx.sess.connections)})
async def help_command(session, name=None, of=None):
    """List commands, or document one.

    name: command ("/name" for root)
    of: connection whose commands are meant (default: the root ones)
    """
    return helpdoc.run(session, name, of)