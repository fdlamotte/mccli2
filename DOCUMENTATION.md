# mccli2 commands

## Root commands

Usable at any time (typed with a leading `/` in the interactive frontend when a connection is current).

### `connect [addr=None] [name=None] [repeater=False] [baud=115200] [kind=None] [pin=None]`

Connect to a companion (BLE, TCP or serial) or to a repeater, room or sensor on a serial line.

- `addr`: [ble:|tcp:|serial:]address, tcp as host[:port] (port 5000 by default); without the kind, it is told from the last scan or from the address (else it is taken for a BLE device); without addr, asks to choose among what a scan finds (BLE and TCP are scanned the first time only, scan again to refresh; kind, repeater, baud and pin narrow the choice)
- `name`: connection name (default: from the address)
- `repeater`: serial line of a repeater, room or sensor: do not try the companion protocol first
- `baud`: serial line speed
- `kind`: ble, tcp or serial: only connect to that kind of target (an address that does not tell its kind is taken for one of it); completion lists only that kind
- `pin`: BLE pin: pairs with the companion (through the OS) using it

### `connections`

List connections.

### `help [name=None]`

List commands, or document one.

- `name`: command ("/name" for root)

### `output [shell=None]`

Show, set or clear the default output of the interactive frontend.

The results of a line without | > or >> are piped to this shell command, as json, one document per line.

- `shell`: shell command, quoted (`output "jq -Cc ."`); off to clear; nothing to show the current one

### `scan [timeout=5.0] [kind=all]`

Scan for what can be connected: BLE companions, TCP companions (mDNS), serial ports.

- `timeout`: seconds (BLE and mDNS)
- `kind`: all, ble, tcp, serial

### `to <name>`

Switch connection ("/" for none).

## Companion commands

Usable when the current connection is a MeshCore.

### `cli <text>`

Run a line in the companion's CLI (used for unknown commands).

### `clock [param=None] [sync=False]`

gets time of the node or sync

param(optional): time value or sync
- `sync`: same as passing sync

Short options: `-s` = `--sync`

### `connect <node> [name=None] [password=None]`

Connect to a repeater, room or sensor via the companion.

- `node`: contact name
- `name`: connection name (default: node)
- `password`: -p; a login is made if there is no path or a password

Short options: `-p` = `--password`

### `contact_info <node>`

Show a contact.

### `contacts`

List contacts.

### `infos`

Show companion infos.

### `msg <node> <text>`

Send a message.

- `node`: contact name (companion only)
- `text`: message

### `node_discover [timeout=5.0]`

Discover nodes in range.

- `timeout`: seconds to wait for answers

### `path <node>`

Show the path to a contact.

### `reset_path <node>`

Reset the path to a contact.

## Repeater, room and sensor commands

Usable when the current connection is a MeshLink.

### `cmd <text>`

Run a line in the node's CLI (used for unknown commands).

### `contact_info`

Show a contact.

### `login [password=]`

Log into the node.

- `password`: -p

Short options: `-p` = `--password`

### `msg <text>`

Send a message.

- `node`: contact name (companion only)
- `text`: message

### `path`

Show the path to a contact.

### `req_status`

Request node status.

### `req_telemetry`

Request node telemetry.

### `reset_path`

Reset the path to a contact.

## Serial repeater, room and sensor commands

Usable when the current connection is a SerialLink.

### `cmd <text>`

Run a line in the node's CLI (used for unknown commands).
