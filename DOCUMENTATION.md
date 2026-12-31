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

### `disconnect [name=None]`

Close a connection, and those made through it.

- `name`: connection name (interactive: the current one by default)

### `formatter <key> [command=None] [delete=False] [empty=False]`

Manage formatters

- `key`: a command or an event
- `command`: jq string
- `delete`: delete entry from the dict
- `empty`: make an empty formatter

Short options: `-d` = `--delete`, `-e` = `--empty`

### `help [name=None] [of=None]`

List commands, or document one.

- `name`: command ("/name" for root)
- `of`: connection whose commands are meant (default: the root ones)

### `preset_mute [name=None]`

Mute a channel or contact on the companions connected from now on

- `name`: channel or contact name; nothing lists the presets

### `preset_scope [name=None] [scope=None]`

Scope of a channel or contact for the companions connected from now on

- `name`: channel or contact name; nothing lists the presets
- `scope`: scope name, * for unscoped, 0 removes the preset; nothing shows it

### `preset_unmute [name=None]`

Remove a mute preset

- `name`: channel or contact name; nothing removes all the presets

### `scan [timeout=5.0] [kind=all]`

Scan for what can be connected: BLE companions, TCP companions (mDNS), serial ports.

- `timeout`: seconds (BLE and mDNS)
- `kind`: all, ble, tcp, serial

### `set_prompt [script=None] [delete=False]`

Set the prompt, as a jq script.

- `script`: gives the text from: conn, type (companion, link or serial), device, gateway, peer, chat (contact or channel), companion (the connection gone through), target (who is talked to: the peer, or the node of a link), kind (client, repeater, room, sensor or channel), contact, channel, path, scope, unread, total_unread; colors as for formatter; helpers: route, scoped, waiting (|path, |scope, (unread), empty if none), tint(kind), colored(text) by the kind of the target; nothing shows the current one
- `delete`: -d; go back to the default prompt

Short options: `-d` = `--delete`

### `unread`

The unread messages of all the companions.

## Companion commands

Usable when the current connection is a MeshCore.

### `add_channel <name> [channel_key=None]`

Add a channel, in the first free slot

- `name`: channel name
- `channel_key`: 32 hex digits, random if not given (see the result); none for a # name, whose key comes from the name

### `advert [flood=False]`

Send an advert

- `flood`: flood advert

Short options: `-f` = `--flood`

### `attach_event [type=None]`

Show the events of a type as they arrive.

- `type`: advert, path, contact, rxlog or telemetry; nothing to list the attached ones

### `auto_fetch [state=None]`

Fetch messages as they arrive, or leave them in the companion.

- `state`: on (those already waiting are fetched first) or off; nothing to show the current one

### `chan [chan=0] [text=]`

Send a message through a channel

- `chan`: channel number or name
- `text`: text to send

### `channel_mute [channel=None]`

Mute a channel on this companion: its messages are kept, and shown when unmuted or entered with `to`

- `channel`: channel number or name; nothing lists the muted ones

### `channel_scope [channel=None] [scope=None]`

Scope of a channel on this companion, applied when entering it with `to`

- `channel`: channel number or name; nothing lists the scopes
- `scope`: scope name, * for unscoped, 0 removes it; nothing shows it

### `channel_unmute [channel=None]`

Unmute a channel on this companion, and show the messages kept

- `channel`: channel number or name; nothing unmutes all the channels

### `channels`

Get channels from companion

### `cli <text>`

Run a line in the companion's CLI (used for unknown commands).

### `clock [param=None] [sync=False]`

gets time of the node or sync

param(optional): time value or sync
- `sync`: same as passing sync

Short options: `-s` = `--sync`

### `connect <node> [name=None] [password=None] [timeout=0.0] [nowait=False]`

Connect to a repeater, room or sensor via the companion.

- `node`: contact name
- `name`: connection name (default: node)
- `password`: -p; a login is made if there is no path or a password
- `timeout`: -t; seconds to wait for the answer to the login (0: what the companion suggests)
- `nowait`: -a; do not wait for the answer to the login, it is shown when it comes

Short options: `-p` = `--password`, `-t` = `--timeout`, `-a` = `--nowait`

### `contact_cli <node> <text>`

Run a line in a contact's CLI.

### `contact_flags <node> [field=None] [value=None] [json=False]`

Show or set the flags of a contact.

- `field`: nothing shows all flags; a decimal or 0x-prefixed hexadecimal value sets all flags, or a flag name selects one field
- `value`: for a named field, its new boolean value
- `json`: -j; show flags and their bit decomposition as JSON

Short options: `-j` = `--json`

### `contact_info <node>`

Show a contact.

### `contact_mute [node=None]`

Mute a contact on this companion: its messages are kept, and shown when unmuted or on entering its chat with `to`

- `node`: contact name; nothing lists the muted ones

### `contact_path <node> [path=None]`

Show or set the path to a contact.

- `node`: contact name (companion only)
- `path`: nothing shows the current path; hops in hex, like aabb,ccdd, with an optional :mode (bytes per hop, minus 1), or 0 for direct

### `contact_scope [node=None] [scope=None]`

Scope of a contact on this companion, applied when entering its chat with `to`

- `node`: contact name; nothing lists the scopes
- `scope`: scope name, * for unscoped, 0 removes it; nothing shows it

### `contact_trace <node> [toDest=False]`

Trace the path to a contact and back, to get the SNR at each hop.

The trace goes to a repeater or a room; for other contacts, it stops at the last repeater on the path.

- `toDest`: -d; go to the contact whatever its type (a sensor that repeats, for instance)

Short options: `-d` = `--toDest`

### `contact_unmute [node=None]`

Unmute a contact on this companion, and show the messages kept

- `node`: contact name; nothing unmutes all the contacts

### `contacts`

List contacts.

### `detach_event <type>`

Stop showing the events of a type.

- `type`: one given to attach_event

### `get [name=None] [json=False]`

Get a companion setting, or the complete companion snapshot.

Short options: `-j` = `--json`

### `infos`

Show companion infos.

### `login <node> [password=] [timeout=0.0] [nowait=False]`

Log into a repeater, room or sensor.

- `node`: contact name (companion only)
- `password`: -p
- `timeout`: -t; seconds to wait for the answer (0: what the companion suggests)
- `nowait`: -a; only send the login: the answer is shown when it comes, until another login or request replaces it

Short options: `-p` = `--password`, `-t` = `--timeout`, `-a` = `--nowait`

### `msg <node> <text>`

Send a message, and wait for its ack.

- `node`: contact name (companion only)
- `text`: message
- `retries`: -r; how many times to send again if no ack comes back (interactive: 3 by default)
- `floodAfter`: -a; attempts made on the known path before it is reset, to flood
- `maxFlood`: -f; maximum attempts made while flooding
- `timeout`: -t; seconds to wait for the ack of each attempt (0: what the companion suggests)
- `noack`: -n; send once and do not wait for the ack

Short options: `-r` = `--retries`, `-a` = `--floodAfter`, `-f` = `--maxFlood`, `-t` = `--timeout`, `-n` = `--noack`

### `node_discover [timeout=5.0]`

Discover nodes in range.

- `timeout`: seconds to wait for answers

### `remove_channel <chan>`

Remove a channel

- `chan`: channel number or name

### `reset_path <node>`

Reset the path to a contact.

### `scope [scope=None] [force_unscoped=False]`

Show or set the scope

- `scope`: nothing shows it; a scope name sets it, 0 goes back to the device default, * sends unscoped
- `force_unscoped`: same as *

Short options: `-u` = `--force_unscoped`

### `set <name> <value> [json=False]`

Set a companion setting, or fall back to the companion CLI.

Short options: `-j` = `--json`

### `trace <path>`

Trace a path, to get the SNR at each hop.

- `path`: hashes of the repeaters, as 6a,61 or 6a61; append :1 (2 bytes) or :2 (4 bytes) to a path without commas

### `unread`

List the muted channels and contacts, with the number of messages not shown yet.

## Repeater, room and sensor commands

Usable when the current connection is a MeshLink.

### `cmd <text>`

Run a line in the node's CLI (used for unknown commands).

### `contact_cli <text>`

Run a line in a contact's CLI.

### `contact_flags [field=None] [value=None] [json=False]`

Show or set the flags of a contact.

- `field`: nothing shows all flags; a decimal or 0x-prefixed hexadecimal value sets all flags, or a flag name selects one field
- `value`: for a named field, its new boolean value
- `json`: -j; show flags and their bit decomposition as JSON

Short options: `-j` = `--json`

### `contact_info`

Show a contact.

### `contact_path [path=None]`

Show or set the path to a contact.

- `node`: contact name (companion only)
- `path`: nothing shows the current path; hops in hex, like aabb,ccdd, with an optional :mode (bytes per hop, minus 1), or 0 for direct

### `contact_trace [toDest=False]`

Trace the path to a contact and back, to get the SNR at each hop.

The trace goes to a repeater or a room; for other contacts, it stops at the last repeater on the path.

- `toDest`: -d; go to the contact whatever its type (a sensor that repeats, for instance)

Short options: `-d` = `--toDest`

### `login [password=] [timeout=0.0] [nowait=False]`

Log into a repeater, room or sensor.

- `node`: contact name (companion only)
- `password`: -p
- `timeout`: -t; seconds to wait for the answer (0: what the companion suggests)
- `nowait`: -a; only send the login: the answer is shown when it comes, until another login or request replaces it

Short options: `-p` = `--password`, `-t` = `--timeout`, `-a` = `--nowait`

### `msg <text>`

Send a message, and wait for its ack.

- `node`: contact name (companion only)
- `text`: message
- `retries`: -r; how many times to send again if no ack comes back (interactive: 3 by default)
- `floodAfter`: -a; attempts made on the known path before it is reset, to flood
- `maxFlood`: -f; maximum attempts made while flooding
- `timeout`: -t; seconds to wait for the ack of each attempt (0: what the companion suggests)
- `noack`: -n; send once and do not wait for the ack

Short options: `-r` = `--retries`, `-a` = `--floodAfter`, `-f` = `--maxFlood`, `-t` = `--timeout`, `-n` = `--noack`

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

## Interactive mode commands

Only in the interactive frontend, usable at any time. In a chat, a line is a message unless it starts with `./` (command on the contact), `../` (command of the companion) or `/` (root command). Out of a chat, `./` is the current connection and `../` the root.

### `to <name>`

Go to a connection, or talk to a contact or a channel of a companion.

- `name`: contact or channel of the current companion; /connection, /connection/contact, .. to go back one level, ../name for a neighbour, / for the root (at the root, the / of a connection is not needed)

- `Note`: to is always available, even in a chat
