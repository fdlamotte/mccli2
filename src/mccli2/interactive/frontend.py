"""The prompt."""
import shlex

from meshcore import MeshCore
from prompt_toolkit import PromptSession
from prompt_toolkit.application import in_terminal
from prompt_toolkit.shortcuts import radiolist_dialog
from prompt_toolkit.patch_stdout import patch_stdout

from .. import kernel
from ..backend_companion import scope_of
from ..backend_mesh import MeshLink
from . import config, formatter, navigation, unread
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

def path_suffix(contact):
    """|path of a contact, as meshcore-cli shows it (first byte of each hop, |0 if direct); "" when flooding."""
    length = contact.get("out_path_len", -1) if contact else -1
    if length < 0:
        return ""
    step = 2 * (contact.get("out_path_hash_mode", 0) + 1)
    return "|" + ("".join(contact["out_path"][i * step:i * step + 2] for i in range(length)) or "0")

def prompt(here, directory=None):
    """`directory`: where the messages of muted chats are kept, to tell how many the companion has."""
    con = here.sess.connections.get(here.conn, (None,))[0]
    conn = here.conn
    if directory and isinstance(con, MeshCore) and (n := sum(unread.waiting(directory, here, con).values())):
        conn = f"{conn}({n})"
    if isinstance(con, MeshLink):
        contact = con.mc.get_contact_by_key_prefix(con.prefix) or con.contact
        text = f"{here.conn}{path_suffix(contact)}/> "
    elif here.peer:
        contact = con.contacts.get(here.send.get("node")) if isinstance(con, MeshCore) and here.send else None
        scope = scope_of(con, "current_scope")   # the one in force, shown if it is not the default of the device
        text = f"{conn}/{here.peer}{path_suffix(contact)}{'|' + scope if scope else ''}> "
    else:
        text = f"{conn or '-'}/> "
    return formatter.printable(text).replace("\n", " ")   # names are chosen by other people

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
    p_sess = PromptSession(completer=MeshCompleter(here, candidates), history=config.open_history(directory))
    with patch_stdout(raw=True):
        sess.spawn(startup(here, devices, script))

        while True:
            try:
                line = await p_sess.prompt_async(lambda: prompt(here, directory), refresh_interval=1)   # a path can change while we wait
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