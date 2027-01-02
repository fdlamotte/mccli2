# commands available in interactive
import asyncio

from meshcore import MeshCore

from ..backend_companion import MIN_PREFIX, get_channels
from ..commands.base import command
from ..commands.channels import muted_channels
from ..commands.contacts import muted_contacts
from . import navigation, prompt
from .formatter import add_formatter, remove_formatter
from ..helpers.line_parser import tokenize
from ..helpers.errors import CmdError, ERR_USAGE, error_dict
from ..helpers.duration import parse_duration
from ..helpers.jobs import current_job, waiting
from .. import kernel
from .secret_lines import has_secret

@command(session=True, everywhere=True, interactive=True,
         complete={"name": lambda ctx: navigation.destinations(navigation.here, ctx.text)})
async def to(sess, name):
    """Go to a connection, or talk to a contact or a channel of a companion.

    name: contact or channel of the current companion; /connection, /connection/contact, .. to go back one level, ../name for a neighbour, / for the root (at the root, the / of a connection is not needed)

    Note: to is always available, even in a chat
    """
    return await navigation.go(navigation.here, name)

@command(session=True, interactive=True)
async def preset_scope(sess, name=None, scope=None):
    """
    Scope of a channel or contact for the companions connected from now on

    name: channel or contact name; nothing lists the presets
    scope: scope name, * for unscoped, 0 removes the preset; nothing shows it
    """
    presets = sess.preset_scopes
    if name is None:
        return {"preset_scopes": dict(presets)}
    if scope in ("0", ""):
        presets.pop(name.lower(), None)
    elif scope is not None:
        presets[name.lower()] = scope
    return {"name": name, "scope": presets.get(name.lower())}

@command(session=True, interactive=True)
async def preset_mute(sess, name=None):
    """
    Mute a channel or contact on the companions connected from now on

    name: channel or contact name; nothing lists the presets
    """
    if name is None:
        return {"preset_mutes": sorted(sess.preset_mutes)}
    sess.preset_mutes.add(name.lower())
    return {"name": name, "mute": "on"}

@command(session=True, interactive=True)
async def preset_unmute(sess, name=None):
    """
    Remove a mute preset

    name: channel or contact name; nothing removes all the presets
    """
    if name is None:
        sess.preset_mutes.clear()
        return {"preset_mutes": []}
    sess.preset_mutes.discard(name.lower())
    return {"name": name, "mute": "off"}

@command(session=True, shorts={"d": "delete", "e": "empty"}, interactive=True)
async def formatter (sess, key, command=None, delete=False, empty=False):
    """ Manage formatters

    key: a command or an event
    command: jq string
    delete: delete entry from the dict
    empty: make an empty formatter 
    """
    if delete:
        remove_formatter(key)
    elif empty:
        add_formatter(key, "empty")
    elif command == None:
        raise CmdError("You need to specify a command")
    else:
        add_formatter(key, command)
    return {"status": "ok"}

async def unread_of(mc, sess):
    """The muted channels and contacts of a companion, with the number of messages kept of each."""
    counts = sess.kept_counts(mc)
    names = {f"ch{c['channel_idx']}": c["channel_name"] for c in await muted_channels(mc)}
    names |= {c["public_key"][:MIN_PREFIX]: c["adv_name"] for c in await muted_contacts(mc)}
    for key in counts.keys() - names.keys():   # kept, but no longer in the channels or contacts
        if key.startswith("ch"):
            name = next((c["channel_name"] for c in await get_channels(mc) if f"ch{c['channel_idx']}" == key), "")
        else:
            name = (mc.get_contact_by_key_prefix(key) or {}).get("adv_name", "")
        names[key] = name or key
    found = [{"key": k, "name": n, "unread": counts.get(k, 0)} for k, n in names.items()]
    return {"device": (mc.self_info or {}).get("name", ""),
            "unread": sorted(found, key=lambda e: (-e["unread"], e["name"].lower()))}

@command(on=MeshCore, session=True, name="unread")
async def companion_unread(mc, sess):
    """List the muted channels and contacts, with the number of messages not shown yet."""
    return await unread_of(mc, sess)

@command(session=True, name="unread", interactive=True)
async def session_unread(sess):
    """The unread messages of all the companions."""
    res = []
    for name, (mc, lock) in list(sess.connections.items()):
        if isinstance(mc, MeshCore):
            async with lock:
                res.append({"source": name, **await unread_of(mc, sess)})
    return {"companions": res}

@command(session=True, shorts={"d": "delete"}, interactive=True)
async def set_prompt(sess, script=None, delete=False):
    """Set the prompt, as a jq script.

    script: gives the text from: conn, type (companion, link or serial), device, gateway, peer, chat (contact or channel), companion (the connection gone through), target (who is talked to: the peer, or the node of a link), kind (client, repeater, room, sensor or channel), contact, channel, path, scope, unread, total_unread; colors as for formatter; helpers: route, scoped, waiting (|path, |scope, (unread), empty if none), tint(kind), colored(text) by the kind of the target; nothing shows the current one
    delete: -d; go back to the default prompt
    """
    if delete:
        sess.prompt = None
    elif script is None:
        return {"prompt": sess.prompt[0] if sess.prompt else prompt.DEFAULT}
    else:
        try:
            fn = prompt.compiled(script)
            fn(prompt.data(navigation.here))   # an error of the script is better told now
        except Exception as e:
            raise CmdError(f"bad prompt: {e}")
        sess.prompt = (script, fn)
    return {"status": "ok"}

def reader(remain):
    """() -> (command, tag) of `remain`, a line read where it was typed, for the commands that run one later."""
    from .process import compile_line, typed_at   # process reads commands, this module is some of them
    if not remain:
        raise CmdError("no command to run", ERR_USAGE)
    at = typed_at.get()
    def read():
        try:
            cmd, tag, moves = compile_line(at, remain)
        except ValueError as e:
            raise CmdError(str(e), ERR_USAGE) from e
        if moves:
            raise CmdError("to cannot be run later", ERR_USAGE)
        return cmd, tag
    return read

def show_job(label, remain):
    """Makes jobs show the command with its line, unless it holds a secret."""
    if not has_secret([t[0] for t in tokenize(remain)[0] if not t[3]]):
        current_job.get().label = f"{label} {remain}"

def emit_all(sess, results, tag):
    """False if nobody reads any more."""
    for res in results:
        if sess.emit_result({**res, "source": res.get("source", tag)}) is False:
            return False
    return True

@command(session=True, everywhere=True, interactive=True, shorts={"p": "period", "c": "count"})
async def repeat(sess, period, *, count=-1, remain=""):
    """Run a command again and again, until killed.

    period: time between the end of a run and the next one: seconds, or a number followed by s, m, h, or d
    count: number of runs, -1 for no limit

    The command follows the options, as in `repeat 60 msg bob hello` or `repeat -p60 msg bob hello`; quote it to repeat several: `repeat -p5m "clock; advert"`
    """
    seconds = parse_duration(period, default_unit="s")
    if seconds < 1:
        raise CmdError("period must be at least 1 second", ERR_USAGE)
    if count == 0 or count < -1:
        raise CmdError("count is -1 or a positive number", ERR_USAGE)
    read = reader(remain)
    show_job(f"repeat -p{period}", remain)
    done = 0
    while True:
        try:   # read at each run: what a word means can change
            cmd, tag = read()
        except CmdError as e:
            if not done:
                raise
            tag, results = "-", [error_dict(e)]
        else:
            results = kernel.flat(await kernel.run(sess, cmd))
        if not emit_all(sess, results, tag):
            return   # the process reading us is gone
        done += 1
        if done == count:
            return
        with waiting("timer"):
            await asyncio.sleep(seconds)

@command(session=True, everywhere=True, interactive=True, shorts={"d": "delay"})
async def retry(sess, retries, *, delay="0", remain=""):
    """Run a command, and again while it fails.

    retries: number of new attempts after a failure
    delay: wait before each new attempt: seconds, or a number followed by s, m, h, or d

    Only the results of the last attempt are given. The command follows, as in `retry 3 msg bob hello`; quote it to retry several: `retry -d10 3 "clock; advert"`
    """
    try:
        retries = int(retries)
    except ValueError:
        retries = -1
    if retries < 0:
        raise CmdError("retries is a number, 0 or more", ERR_USAGE)
    seconds = parse_duration(delay, default_unit="s")
    read = reader(remain)
    for attempt in range(retries + 1):
        show_job(f"retry {attempt}/{retries}", remain)
        cmd, tag = read()
        results = kernel.flat(await kernel.run(sess, cmd))
        code = kernel.error_code(results)
        if not code or code == ERR_USAGE or attempt == retries:   # a badly written command will not get better
            break
        with waiting("timer"):
            await asyncio.sleep(seconds)
    emit_all(sess, results, tag)
    if code:   # an error of ours too, so that what follows in a sequence is not run
        raise CmdError(f"failed after {attempt + 1} attempt(s)", code)