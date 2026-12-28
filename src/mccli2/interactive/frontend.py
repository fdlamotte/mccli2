"""The prompt."""
import shlex

from prompt_toolkit import PromptSession
from prompt_toolkit.application import in_terminal
from prompt_toolkit.shortcuts import radiolist_dialog
from prompt_toolkit.patch_stdout import patch_stdout

from .. import kernel
from . import formatter
from .completer import MeshCompleter, candidates
from .process import process_line
from .navigation import Here

async def select(title, text, values):
    """Asks to choose among (value, label), as meshcore-cli -S does; None if the person gives up."""
    async with in_terminal():   # the terminal is lent by the prompt, which is waiting for a line
        return await radiolist_dialog(title=title, text=text, values=values).run_async()

async def startup(here, devices):
    """Async startup tasks."""
    sess = here.sess
    if sess.startup_scan:
        sess.emit_result(await kernel.run(sess, {"cmd": "scan"}))
    for d in devices:
        process_line(here, f"/connect {shlex.quote(d)}")   # a device name may hold spaces or operators

def process_event(res):
    formatter.display_formatted(res)

def prompt(here):
    text = f"{here.conn}/{here.peer}> " if here.peer else f"{here.conn or '-'}/> "
    return formatter.printable(text).replace("\n", " ")   # names are chosen by other people

async def begin(sess, devices=[]):
    from . import navigation, commands
    here = navigation.here = Here(sess)
    sess.on_connected = here.move
    def leave(names):
        if here.conn in names:
            here.move(None)
    sess.on_disconnected = leave
    sess.sync_on_connect = True
    sess.auto_message_fetching = True
    sess.preload_contacts = True
    sess.auto_update_contacts = True
    sess.display_result = formatter.display_formatted
    sess.display = process_event
    sess.select = select
    p_sess = PromptSession(completer=MeshCompleter(here, candidates))
    with patch_stdout(raw=True):
        sess.spawn(startup(here, devices))

        while True:
            try:
                line = await p_sess.prompt_async(lambda: prompt(here))
            except EOFError:        # ^D leaves the chat, then the program
                if not here.peer:
                    break
                here.move(here.conn)
                continue
            except KeyboardInterrupt:
                break
            if not line.strip():
                continue
            else:
                process_line(here, line)