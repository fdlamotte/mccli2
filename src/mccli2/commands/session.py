"""Commands operating on the current session."""
import asyncio

from prompt_toolkit import PromptSession
from prompt_toolkit.patch_stdout import patch_stdout

from ..helpers import helpdoc
from ..helpers.duration import parse_duration
from .base import command

@command(session=True, everywhere=True)
async def echo(sess, text):
    """Echo text."""
    return {"text": text}

@command(session=True, everywhere=True)
async def sleep(sess, duration=1):
    """Wait for a duration.

    duration: seconds, or a number followed by s, m, h, or d
    """
    await asyncio.sleep(parse_duration(duration, default_unit="s"))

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