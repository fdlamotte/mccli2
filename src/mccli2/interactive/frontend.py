"""The prompt."""
import shlex

from meshcore import MeshCore
from prompt_toolkit import PromptSession
from prompt_toolkit.formatted_text import ANSI
from prompt_toolkit.application import in_terminal
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.shortcuts import radiolist_dialog
from prompt_toolkit.patch_stdout import patch_stdout

from .. import kernel
from . import config, formatter, navigation, prompt, unread
from .completer import MeshCompleter, candidates
from .process import process_line
from .navigation import Here

async def select(title, text, values):
    """Asks to choose among (value, label), as meshcore-cli -S does; None if the person gives up."""
    async with in_terminal():   # the terminal is lent by the prompt, which is waiting for a line
        return await radiolist_dialog(title=title, text=text, values=values).run_async()

async def run_script(here, lines):
    """Runs lines as if typed, each one when the previous is done."""
    for line in lines:
        task = process_line(here, line)
        if task:
            await task

async def startup(here, devices, script=()):
    """Async startup tasks."""
    sess = here.sess
    if sess.startup_scan:
        sess.emit_result(await kernel.run(sess, {"cmd": "scan"}))
    await run_script(here, script)   # before the devices asked for are connected
    for d in devices:
        process_line(here, f"/connect {shlex.quote(d)}")   # a device name may hold spaces or operators

def process_event(res):
    formatter.display_formatted(res)

async def begin(sess, devices=[], init=None, no_init=False):
    directory = config.config_dir()
    script = [] if no_init else config.init_lines(directory, init)   # first: a script asked for may be missing
    from . import commands
    here = navigation.here = Here(sess)
    def enter(name):
        here.move(name)
        sess.show_kept()   # a room connected to may have been muted
    sess.on_connected = enter
    sess.hide = lambda mc, event: unread.keep(directory, here, mc, event)
    sess.show_kept = lambda mc=None, source=None: unread.flush_all(directory, here, process_event, mc, source)
    sess.kept_counts = lambda mc: unread.waiting(directory, here, mc)
    def leave(names):
        if here.conn in names:
            here.move(None)
    sess.on_disconnected = leave
    sess.sync_on_connect = True
    sess.reset_scope_on_connect = True
    sess.auto_message_fetching = True
    sess.preload_contacts = True
    sess.auto_update_contacts = True
    sess.display_result = formatter.display_formatted
    sess.display = process_event
    sess.select = select
    bindings = KeyBindings()

    @bindings.add("escape")
    def _(event):
        event.app.current_buffer.cancel_completion()

    p_sess = PromptSession(completer=MeshCompleter(here, candidates),
                           history=config.open_history(directory),
                           key_bindings=bindings)
    p_sess.app.ttimeoutlen = 0.2
    p_sess.app.timeoutlen = 0.2
    with patch_stdout(raw=True):
        sess.spawn(startup(here, devices, script))

        while True:
            try:
                line = await p_sess.prompt_async(lambda: ANSI(prompt.render(here, directory)), refresh_interval=1)   # a path can change while we wait
            except EOFError:        # ^D leaves the chat, then the program
                if not here.peer:
                    break
                here.move(here.conn)
                sess.spawn(navigation.leave_scope(sess, here.conn))
                continue
            except KeyboardInterrupt:
                break
            if not line.strip():
                continue
            else:
                process_line(here, line)

    for conn in list(sess.connections):   # the companion would keep the scope after we are gone
        await navigation.leave_scope(sess, conn)