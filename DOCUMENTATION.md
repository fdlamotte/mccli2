# mccli2 commands

## Root commands

Usable at any time (typed with a leading `/` in the interactive frontend when a connection is current).

### `connect <addr> [name=None]`

Connect to a companion over BLE.

- `addr`: address or name (see scan)
- `name`: connection name (default: addr)

### `connect_serial <port> [name=None] [baud=115200]`

Connect to a repeater, room or sensor on a serial line, through its CLI.

- `port`: serial port, by name or device (see scan_serial)
- `name`: connection name (default: the port's name)
- `baud`: line speed

### `connections`

List connections.

### `help [name=None]`

List commands, or document one.

- `name`: command ("/name" for root)

### `scan [timeout=5.0]`

Scan for BLE devices.

- `timeout`: seconds

### `scan_serial`

List the serial ports.

### `to <name>`

Switch connection ("/" for none).

## Companion commands

Usable when the current connection is a MeshCore.

### `cli <text>`

Run a line in the companion's CLI (used for unknown commands).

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
