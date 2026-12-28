"""Where to connect: the kinds of targets, how they are written, and how a typed word becomes one.

A target is written `kind:address` (`ble:`, `tcp:`, `serial:`), or without the kind when
it can be told from the address or from the last scan.
"""
import re
from dataclasses import dataclass
from pathlib import PurePath

from ..backend_companion import DEFAULT_TCP_PORT

KINDS = ("ble", "tcp", "serial")

_MAC = re.compile(r"[0-9a-f]{2}([:-][0-9a-f]{2}){5}", re.I)
_UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)   # a BLE address on macOS
_COM = re.compile(r"COM\d+", re.I)
_IPV4 = re.compile(r"\d{1,3}(\.\d{1,3}){3}(:\d+)?")
_HOST_PORT = re.compile(r"[^\s:/\[\]]+:\d{1,5}")


@dataclass(frozen=True)
class Target:
    kind: str
    address: str              # BLE address or name, host, serial device
    name: str = None          # what a scan calls it
    port: int = None          # tcp
    description: str = ""

    def default_name(self):
        """Name of the connection when the user gives none."""
        if self.kind == "tcp":
            return self.name or (self.address if self.port == DEFAULT_TCP_PORT else f"{self.address}:{self.port}")
        if self.kind == "serial":
            return PurePath(self.address).name
        return self.name or self.address


def split_host_port(text):
    """(host, port) of `host`, `host:port`, `[v6]:port`; the port defaults to DEFAULT_TCP_PORT."""
    text = text.strip()
    if m := re.fullmatch(r"\[(?P<host>[^\]]+)\](?::(?P<port>\w*))?", text):
        host, port = m["host"], m["port"]
    elif text.count(":") == 1:
        host, _, port = text.partition(":")
    else:   # a name, an IPv4 address, or a bare IPv6 one
        host, port = text, None
    if not host:
        raise ValueError(f"no host in {text!r}")
    if port and not port.isdigit():
        raise ValueError(f"bad port {port!r}")
    port = int(port) if port else DEFAULT_TCP_PORT
    if not 0 < port < 65536:
        raise ValueError(f"bad port {port}")
    return host, port


def explicit(text):
    """The target of a text that starts with its kind ("tcp:host:5000"); None if it does not."""
    kind, sep, rest = text.partition(":")
    if not sep or kind.lower() not in KINDS:
        return None
    kind = kind.lower()
    if not rest:
        raise ValueError(f"no address after {kind}:")
    if kind == "tcp":
        host, port = split_host_port(rest)
        return Target("tcp", host, port=port)
    return Target(kind, rest)


def guess(text):
    """The target of a text that only one kind of address looks like; None if it could be anything."""
    if text.startswith("/") or _COM.fullmatch(text):
        return Target("serial", text)
    if _MAC.fullmatch(text) or _UUID.fullmatch(text):
        return Target("ble", text)
    if _IPV4.fullmatch(text) or _HOST_PORT.fullmatch(text):
        host, port = split_host_port(text)
        return Target("tcp", host, port=port)
    return None


def of_kind(text, kind):
    """The target of a text that is known to be of that kind, whatever its shape."""
    if kind == "tcp":
        host, port = split_host_port(text)
        return Target("tcp", host, port=port)
    return Target(kind, text)


def resolve(text, known=(), kind=None):
    """The target `text` stands for, or None if nothing tells (the caller then tries BLE).

    Raises ValueError for an address that is written badly, or of another kind than the one asked."""
    if kind is not None and kind not in KINDS:
        raise ValueError(f"kind is one of {', '.join(KINDS)}")

    def checked(t):
        if kind not in (None, t.kind):
            raise ValueError(f"{text} is a {t.kind} target, not a {kind} one")
        return t

    if (t := explicit(text)) is not None:
        return checked(t)
    usable = [t for t in known if kind in (None, t.kind)]
    for t in usable:
        if text == t.address:
            return t
    t = guess(text)   # before the names: a device is free to advertise an address that is not its own
    if t is not None:
        return checked(t)
    named = {(t.kind, t.address, t.port): t for t in usable if t.name == text}
    local = [t for t in named.values() if t.kind == "serial"]   # the name of a port of this machine
    if local:
        return local[0]
    if len(named) > 1:
        which = ", ".join(f"{t.kind}:{t.address}" + (f":{t.port}" if t.port else "") for t in named.values())
        raise ValueError(f"several devices are called {text!r}, use one of: {which}")
    if named:
        return next(iter(named.values()))
    return None if kind is None else of_kind(text, kind)