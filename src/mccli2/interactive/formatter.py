import jq, json, re
from datetime import datetime
from ..helpers.errors import CmdError

# what a terminal or a reader would take for more than text: control characters and bidirectional overrides
UNPRINTABLE = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028-\u202e\u2066-\u2069]")

def printable(value):
    """`value` with no unprintable character left in its strings; new lines and tabs are kept."""
    if isinstance(value, str):
        return UNPRINTABLE.sub(" ", value.replace("\r\n", "\n"))
    if isinstance(value, dict):
        return {printable(k): printable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [printable(v) for v in value]
    return value

def format_help(res):
    """Text of the result of the help command."""
    def name(c):
        return ("/" if c["root"] else "") + c["name"]

    if res["help"] is None:
        commands = res["commands"]
        width = max((len(name(c)) for c in commands), default=0)
        lines = [f"{name(c):<{width}}  {c['summary']}".rstrip() for c in commands]
        return "\n".join(lines + ["", "help <command> for the usage of a command"])
    lines = [("/" if res["root"] else "") + res["usage"]]
    if res["doc"]:
        lines += ["", res["doc"]]
    if res["shorts"]:
        lines += ["", "short options: " + ", ".join(f"-{s} = --{n}" for s, n in res["shorts"].items())]
    return "\n".join(lines)

def format_trace(res):
    """A trace as meshcore-cli shows it in classic mode: →SNR→[hash]→SNR→"""
    out = _source_prefix(res)
    for hop in res.get("path", []):
        snr = hop["snr"]
        color = "1;32" if snr >= 10 else "1;31" if snr <= 0 else "1;38;5;247"   # good, bad, else
        out += f"→\033[{color}m{snr:.2f}→\033[0m"
        if "hash" in hop:   # the last SNR is ours: it has none
            out += f"[{hop['hash']}]"
    return out

ATOMIC_GROUPS = {"coords", "radio", "tuning", "auto_add_config", "telemetry_mode", "gps",
                 "allowed_repeat_freqs", "default_scope"}
TELEMETRY_MODE_NAMES = {0: "no", 1: "dev", 2: "all"}

def _scope_view(value):
    return {key: value[source] for key, source in (("name", "scope_name"), ("key", "scope_key"))
            if source in value}

def _json_value(value, level=0, compact=False):
    if compact or not isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, indent=None if compact else 2)
    if not value:
        return "{}"
    pad = "  " * level
    child_pad = "  " * (level + 1)
    lines = ["{"]
    items = list(value.items())
    for index, (key, child) in enumerate(items):
        rendered = (_json_lpp(child, level + 1)
                    if key == "lpp" and isinstance(child, list)
                    else _json_value(_scope_view(child), level + 1, True)
                    if key == "default_scope" and isinstance(child, dict)
                    else _json_value(
                        child, level + 1,
                        key in ATOMIC_GROUPS or key == "stats"
                        or isinstance(key, str) and key.startswith("chan")))
        child_lines = rendered.splitlines()
        lines.append(f'{child_pad}{json.dumps(str(key), ensure_ascii=False)}: {child_lines[0]}')
        lines.extend(child_lines[1:])
        if index + 1 < len(items):
            lines[-1] += ","
    lines.append(f"{pad}}}")
    return "\n".join(lines)

def _json_lpp(value, level=0):
    pad = "  " * level
    item_pad = "  " * (level + 1)
    lines = ["["]
    for index, item in enumerate(value):
        rendered = json.dumps(item, ensure_ascii=False, separators=(", ", ": "))
        if index + 1 < len(value):
            rendered += ","
        lines.append(f"{item_pad}{rendered}")
    lines.append(f"{pad}]")
    return "\n".join(lines)

def _named_value(name, value):
    result = value
    for part in reversed(name.split(".")):
        result = {part: result}
    return result

def _source_prefix(res):
    source = res.get("source")
    return f"\033[32m[{source}]\033[0m " if source else ""

def _format_setting(res):
    prefix = _source_prefix(res)
    force_json = res.get("_json", False)
    if "value" in res:
        value = res["value"]
        setting = res.get("setting", "").split(".")
        atomic = setting[0] != "stats" and (
            setting[-1] in ATOMIC_GROUPS or setting[-1] in ("radio", "coords"))
        if force_json:
            return prefix + _json_value(_named_value(res["setting"], value), compact=True)
        if res.get("setting") in ("telemetry_mode.base", "telemetry_mode.loc",
                                  "telemetry_mode.env") and isinstance(value, int):
            label = TELEMETRY_MODE_NAMES.get(value)
            return prefix + (f"{label} ({value})" if label else str(value))
        if res.get("setting") == "time" and isinstance(value, (int, float)):
            return prefix + datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M:%S")
        if res.get("setting") == "auto_add_config.config" and isinstance(value, int):
            return prefix + f"0x{value:02x}"
        if res.get("setting") == "allowed_repeat_freqs" and isinstance(value, list):
            return prefix + _json_value(value, compact=True)
        if res.get("setting") == "default_scope" and isinstance(value, dict):
            return prefix + _json_value(_scope_view(value), compact=True)
        if setting[-1] == "lpp" and isinstance(value, list):
            return prefix + _json_lpp(value)
        if atomic and not force_json and isinstance(value, dict):
            if "coords" in setting:
                return prefix + f'{value["lat"]},{value["lon"]}'
            if setting[-1] == "radio":
                values = [value[key] for key in ("freq", "bw", "sf", "cr")]
                if "repeat" in value:
                    values.append("on" if value["repeat"] else "off")
                return prefix + ",".join(map(str, values))
        if isinstance(value, str):
            return prefix + value
        return prefix + _json_value(value, compact=atomic or force_json)
    if "settings" in res:
        return prefix + _json_value(res["settings"])
    return res

def _default_result(res):
    return res

COLORS = {"green": 32, "yellow": 33, "cyan": 36, "red": 31, "blue": 34, "magenta": 35, "bold": 1, "bgray": "1;38;5;247", "gray": "38;5;247", "dgreen": "38;5;22"}

PRELUDE = "".join(f'def {name}: "\\u001b[{code}m\\(.)\\u001b[0m"; ' for name, code in COLORS.items()) + r"""
def clean: tostring | gsub("[\u0000-\u001f\u007f-\u009f]"; " ");
def src: if .source then ("[\(.source | clean)]" | green) + " " else "" end;

# time of an epoch: the date is added when it is more than a day away
def when:
  . as $t
  | strflocaltime(if (now - $t | fabs) < 86400 then "%H:%M" else "%y-%m-%d %H:%M" end);

def ago:
  if . >= 86400 then ((. / 86400) | floor | tostring) + "d ago"
  elif . >= 3600 then ((. / 3600) | floor | tostring) + "h ago"
  elif . >= 60 then ((. / 60) | floor | tostring) + "m ago"
  else (tostring + "s")
  end;

# "(time,hops,snr)" of a received message; D: direct, without flooding
def meta:
  [ (.sender_timestamp | numbers | when),
    (.path_len | numbers | if . == 255 then "D" else tostring end),
    (.SNR | numbers | "\(.)dB") ]
  | if length > 0 then "(\(join(",")))" else "" end;
"""

_FLAGS = r'src + if ._json then ({value: .value, bits: .bits} | tojson) else .text // "OK" end'
_NODE_DISCOVER = r'''
    src + ((if ._full then .pubkey else (.name // .pubkey[0:16]) end) | clean)
    + " " + (["NONE", "CLI", "REP", "ROOM", "SENS"][.node_type] // ("t:" + (.node_type | tostring)))
    + " SNR: " + (.SNR_in | tostring)
    + "->" + (.SNR | tostring)
    + " RSSI: ->" + (.RSSI | tostring)
'''
_NEIGHBOURS = r'''
    src + "Got \(.results_count) neighbours out of \(.neighbours_count):"
    + (if .results_count > 0
       then "\n" + ([.neighbours[] |
           "  " + (if .name then "[\(.pubkey[0:8])] \(.name)" else "[\(.pubkey)]" end)
           + " \(.secs_ago | ago), \(.snr)dB"] | join("\n"))
       else ""
       end)
'''
_ACL = r'''
    src + "ACL for \(.name):"
    + (if (.acl | length) > 0
       then "\n" + ([.acl[] |
           "  " + (if .name then "[\(.key)] \(.name)" else "[\(.key)]" end)
           + ": \(.perm_hex)"] | join("\n"))
       else ""
       end)
'''
_CLI = r'src + (.text)'
_CLOCK = r'src + (.text // "OK")'
_OWNER = r'src + (if .owner == "" then "\(.name) has no owner set" else "\(.name) is owned by \(.owner)" end)'
_OWNER_INFO = r'src + "\(.name) runs firmware \(.firmware_version)" + (if .owner then ", owned by \(.owner)" else "" end)'
_REGIONS = r'src + "\(.repeater) repeats \(.regions)"'
_REQ_CLOCK = r'src + (.result | tostring)'

FORMATTERS = {
    "to": "empty",
    "get": _format_setting,
    "set": _format_setting,
    "clock": _format_setting,
    "contact_flags": _FLAGS,
    "flags": _FLAGS,
    "node_discover": r'''
        . as $result
        | if $result._json
          then ($result | src) + "["
             + (if ($result.nodes | length) == 0
                then "]"
                else "\n" + ($result.nodes | map(del(.mc_event_name, .mc_event_id, .tag) | tojson) | join(",\n")) + "]"
                end)
          else ($result | src) + "discover ended, \($result.nodes | length) nodes found"
          end''',
    "DISCOVER_RESPONSE": _NODE_DISCOVER,
    "req_neighbours": _NEIGHBOURS,
    "req_acl": _ACL,
    "help": format_help,
    "trace": format_trace,
    "contact_trace": format_trace,
    "scan": (r'src + "scan result:" + ([.res | to_entries[]'
        r' | "\n \(.key): \(.value | keys | map(clean) | join(", "))"]'
        r' | add // " nothing found")'),
    "connect": (r'src + "connected to \(.connected | clean)"'
        r' + if .gateway then " via \(.gateway | clean)" else "" end'
        r' + if .login.login == "sent" then " (login sent)" else "" end'
        r' + if .login.dropped then " (no longer waiting for \(.login.dropped | clean))" else "" end'
        r' + if .login.no_login then " (no login: \(.login.no_login | clean))" else "" end'),
    # the event of an answer, and the results of the login command
    "login": (r'src + if .event then (if .ok then "\(.node | clean): logged in" + (if .is_admin then " (admin)" else "" end)'
        r' else "\(.node | clean): login refused" | red end)'
        r' elif .logged_in then "logged in: \(.logged_in | clean)"'
        r' else "login sent to \(.node | clean)" + if .dropped then " (no longer waiting for \(.dropped | clean))" else "" end end'),
    "disconnect": r'src + "disconnected: \(.disconnected | map(clean) | join(", "))"',
    "disconnected": r'src + ("connection lost (\(.reason | clean)): \(.closed | map(clean) | join(", "))" | red)',
    "cmd": _CLI,
    "cli": _CLI,
    "setperm": _CLI,
    "req_owner": _OWNER,
    "req_owner_info": _OWNER_INFO,
    "req_regions": _REGIONS,
    "req_clock": _REQ_CLOCK,
    "error": 'src + "error: \\(.error | clean)"',
    "connect.error": 'src + "could not connect: \\(.error | clean)"',
    "msg": "empty",
    "msg_retry": (r'src + "\(.reason | clean) (\(.node | clean)), attempt \(.attempt)/\(.attempts)"'
        r' + if .flood then " (flood)" else "" end'),
    "chan": "empty",
    "preset_scope": "empty",
    "scope": (r'src + "scope: " + if .scope == "*" then "unscoped" elif .scope then (.scope | clean)'
        r' elif .default then "\(.default | clean) (default)" else "none" end'),
    "jobs": (r'src + if .jobs == [] then "no job" else "jobs:" + ([.jobs[] | "\n " + ("  " * .depth // "")'
        r' + "\(.id) \(.cmd | clean)" + (if .conn then " [\(.conn | clean)]" else "" end) + " " + (.state | gray)] | add) end'),
    "echo": ".text | clean",
    "preset_mute": r'if .preset_mutes then "muted presets: \(.preset_mutes | map(clean) | join(", "))" else empty end',
    "preset_unmute": "empty",
    "set_prompt": ".prompt // empty",
    # of a companion, or of each one (command of the session)
    "unread": r'''
        def block: src + "unread messages for \(.device | clean)"
            + ([.unread[] | "\n \(.name | clean): \(.unread)"] | add // "\n no muted channel or contact");
        if .companions == null then block
        elif .companions == [] then "no companion connected"
        else .companions[] | block end''',
    "CONTACT_MSG_RECV": r'src + (.name // .pubkey_prefix | clean | cyan) + (meta | if . != "" then " " + yellow else "" end) + ": " + (.text | clean)',
    "CHANNEL_MSG_RECV": r'src + (.channel_name // "#\(.channel_idx)" | clean | yellow) + (meta | if . != "" then " " + yellow else "" end) + ": " + (.text | clean)',
    "CHANNEL_DATA_RECV": (
        r'src + (.channel_name // "#\(.channel_idx)" | clean | yellow)'
        r' + (meta | if . != "" then " " + yellow else "" end)'
        r' + ": datagram type \(.data_type), \(.data_len) bytes"'
        r' + (if (.payload // "") != "" then " · " + (.payload | clean) else "" end)'),
    # channel messages and adverts; the other packets are not shown
    "RX_LOG_DATA": r'''
        def radio: ("[\(.path | clean)]" | yellow) + " " + ("snr: \(.snr)dB rssi: \(.rssi)" | gray);
        def kind: .adv_type as $t | ["NONE", "CLI", "REP", "ROOM", "SENS"][$t] // ($t | tostring);
        if .payload_typename == "GRP_TXT" then
            src + (.chan_name // .chan_hash | clean | gray) + " " + (.message // "(encrypted)" | clean | dgreen) + " " + radio
        elif .payload_typename == "ADVERT" and .adv_key then
            src + ("Advert for " | gray) + (.adv_name // .adv_key[0:12] | clean | cyan) + ("/" + kind | green)
            + (.adv_timestamp | numbers | " at " + when)
            + (if .adv_lat then " coords: \(.adv_lat),\(.adv_lon)" else "" end)
            + " path: " + radio
        else empty end''',
}

def add_formatter(key, script):
    try:
        fn = jq_formatter(script)
    except ValueError as e:
        raise CmdError(e)
    FORMATTERS[key] = fn

def remove_formatter(key):
    if key in FORMATTERS:
        del FORMATTERS[key]

def jq_formatter(script):
    """Renvoie une fonction res -> str à partir d'un script jq."""
    program = jq.compile(PRELUDE + script)   # ValueError si le script est invalide

    def fmt(res):
        return "\n".join(
            v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
            for v in program.input_value(res).all())

    return fmt

def display_formatted(res):
    res = printable(res)   # names, texts and errors come from other nodes; custom formatters get them too
    cmd = ("cli" if res.get("mc_event_name") == "CLI_REPLY"
           else res.get("req", {}).get("cmd") or res.get("mc_event_name") or res.get("event"))
    name = cmd
    if "error" in res and "connected" not in res:   # connected with a failed login: told as a connect
        name = f"{cmd}.error" if f"{cmd}.error" in FORMATTERS else "error"
    fmt = FORMATTERS.get(name)
    try:
        if isinstance(fmt, str):
            fmt = FORMATTERS[name] = jq_formatter(fmt)
        out = fmt(res) if fmt else _default_result(res)
        if out != "":
            print (out)
    except Exception as e:   # ne jamais perdre un résultat
        print(f"formatter {name}: {e}")
        print(res)