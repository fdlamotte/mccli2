"""Where to connect: the kinds of targets, how they are written, and how a typed word becomes one.

A target is written `kind:address` (`ble:`, `tcp:`, `serial:`, `mesh:`), or without the kind when
it can be told from the address or from the last scan.
"""
import dataclasses
import re
from dataclasses import dataclass
from pathlib import PurePath

KINDS = ("ble", "tcp", "serial", "mesh")
DEFAULT_TCP_PORT = 5000   # the port of a companion's TCP interface
DEFAULT_BAUD = 115200

_MAC = re.compile(r"[0-9a-f]{2}([:-][0-9a-f]{2}){5}", re.I)
_UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)   # a BLE address on macOS
_COM = re.compile(r"COM\d+", re.I)
_IPV4 = re.compile(r"\d{1,3}(\.\d{1,3}){3}(:\d+)?")
_HOST_PORT = re.compile(r"[^\s:/\[\]]+:\d{1,5}")


@dataclass(frozen=True)
class Target:
    kind: str
    address: str              # BLE address or name, host, serial device, contact name
    name: str = None          # what a scan calls it
    port: int = None          # tcp
    via: str = None           # mesh: name of the companion connection the node is reached through
    description: str = ""

    def default_name(self):
        """Name of the connection when the user gives none."""
        if self.kind == "tcp":
            return self.name or (self.address if self.port == DEFAULT_TCP_PORT else f"{self.address}:{self.port}")
        if self.kind == "serial":
            return PurePath(self.address).name
        return self.name or self.address

    def with_via(self, via):
        return dataclasses.replace(self, via=via)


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


def match_mdns(name, services):
    """The mDNS service (see backend_companion.mdns_discover) that `name` designates: the one with that node name,
    else the first whose node name or host name contains it; case does not matter. None if there is none."""
    name = name.lower()
    for s in services:
        if name == s["name"].lower():
            return s
    return next((s for s in services if name in s["name"].lower() or s["host"] and name in s["host"].lower()), None)


def of_kind(text, kind):
    """The target of a text that is known to be of that kind, whatever its shape."""
    if kind == "tcp":
        host, port = split_host_port(text)
        return Target("tcp", host, port=port)
    return Target(kind, text)


def resolve(text, known=(), via=None, kind=None):
    """The target `text` stands for, or None if nothing tells (the caller then tries the contacts, then BLE).

    Raises ValueError for an address that is written badly, or of another kind than the one asked."""
    if kind is not None and kind not in KINDS:
        raise ValueError(f"kind is one of {', '.join(KINDS)}")

    def checked(t):
        if kind not in (None, t.kind):
            raise ValueError(f"{text} is a {t.kind} target, not a {kind} one")
        return t

    if (t := explicit(text)) is not None:
        return checked(t)
    if via is not None:
        return checked(Target("mesh", text, via=via))
    for t in known:
        if kind in (None, t.kind) and text in (t.name, t.address):
            return t
    t = guess(text)
    if t is not None:
        return checked(t)
    return None if kind is None else of_kind(text, kind)
