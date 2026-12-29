"""The messages of muted chats, kept in the configuration directory until they are to be shown, as meshcore-cli does:
<device name>.unread/<chat key>.jsonl. The device is told by its own name, not by the name of the connection."""
import json
import os
import re

from meshcore import MeshCore

from ..backend_companion import MESSAGES, MIN_PREFIX, chat_key, is_muted
from ..backend_mesh import MeshLink
from ..helpers.json_tools import to_dict

KEY = re.compile(r"ch[0-9]+|[0-9a-f]{12}")   # it names a file
UNSAFE = re.compile(r'[\x00-\x1f<>:"/\\|?*]')   # what a file name cannot hold, on one system or another

def device_dir(directory, mc):
    info = getattr(mc, "self_info", None) or {}
    name = info.get("name") or info.get("public_key", "")[:MIN_PREFIX] or "unnamed"
    return directory / f"{UNSAFE.sub('_', name)}.unread"

def current_key(here, mc):
    """The key of the chat of `mc` the person is in, None if they are in none."""
    con = here.sess.connections.get(here.conn, (None,))[0]
    if isinstance(con, MeshLink):
        return con.prefix[:MIN_PREFIX] if con.mc is mc else None
    if con is not mc or not here.send:
        return None
    return f"ch{here.send['chan']}" if "chan" in here.send else here.send["node"][:MIN_PREFIX]

def hidden(here, mc, key):
    return key != current_key(here, mc) and is_muted(mc, key)

def counts(directory, mc):
    """{chat key: number of messages kept}; read from the disk the first time only."""
    if not isinstance(getattr(mc, "unread", None), dict):
        mc.unread = {f.stem: len(read(f)) for f in device_dir(directory, mc).glob("*.jsonl") if KEY.fullmatch(f.stem)}
    return mc.unread

def read(path):
    res = []
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                res.append(json.loads(line))
            except ValueError:
                pass   # a line cut short does not lose the others
    except OSError as e:
        print(f"kept messages not read: {e}")
    return [m for m in res if isinstance(m, dict)]

def keep(directory, here, mc, event):
    """Stores `event` if it is a message of a hidden chat; returns whether it did (else it is to be shown)."""
    if event.type not in MESSAGES:
        return False
    key = chat_key(event.payload)
    if key is None or not KEY.fullmatch(key) or not hidden(here, mc, key):
        return False
    kept = counts(directory, mc)   # before writing, so the new message is not counted twice
    folder = device_dir(directory, mc)
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(folder / f"{key}.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)   # messages are private
        with open(fd, "a", encoding="utf-8") as f:
            f.write(json.dumps(to_dict(event)) + "\n")
    except OSError as e:
        print(f"message not kept: {e}")
        return False
    kept[key] = kept.get(key, 0) + 1
    return True

def flush(directory, here, mc, source, show):
    """Shows with `show`, and forgets, the messages kept of the chats of `mc` that are not hidden any more."""
    kept = counts(directory, mc)
    messages = []
    for key in [k for k in kept if not hidden(here, mc, k)]:
        path = device_dir(directory, mc) / f"{key}.jsonl"
        found = read(path)
        try:
            path.unlink(missing_ok=True)
        except OSError as e:
            print(f"kept messages not removed: {e}")
        messages += found
        del kept[key]
    for message in sorted(messages, key=lambda m: m.get("sender_timestamp", 0)):
        show({**message, "source": source})

def flush_all(directory, here, show, mc=None, source=None):
    """flush for `mc`, connected as `source`; without them, for every companion of the session."""
    found = [(mc, source)] if mc is not None else [(c, n) for n, (c, _) in here.sess.connections.items()
                                                    if isinstance(c, MeshCore)]
    for companion, name in found:
        flush(directory, here, companion, name, show)

def indicator(directory, here):
    """[number of messages kept and hidden] for the prompt, "" if there is none."""
    n = sum(v for c, _ in here.sess.connections.values() if isinstance(c, MeshCore)
            for k, v in counts(directory, c).items() if hidden(here, c, k))
    return f"[{n}]" if n else ""
