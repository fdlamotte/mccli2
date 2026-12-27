import jq, json
from ..helpers.errors import CmdError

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

COLORS = {"green": 32, "yellow": 33, "cyan": 36, "red": 31, "bold": 1}

PRELUDE = (
    r'def clean: tostring | gsub("[\u0000-\u001f\u007f-\u009f]"; " "); '
    + "".join(rf'def {name}: "\u001b[{code}m\(.)\u001b[0m"; ' for name, code in COLORS.items())
    + r'def src: if .source then ("[\(.source | clean)]" | green) + " " else "" end; '
)

FORMATTERS = {
    "help": format_help,
    "scan": (r'src + "scan result:" + ([.res | to_entries[]'
        r' | "\n \(.key): \(.value | keys | map(clean) | join(", "))"]'
        r' | add // " nothing found")'),
    "connect": (r'src + "connected to \(.connected | clean)"'
        r' + if .gateway then " via \(.gateway | clean)" else "" end'
        r' + if .login.no_login then " (no login: \(.login.no_login | clean))" else "" end'),
    "cmd": r'src + (.text)',
    "cli": r'src + (.text)',
    "error": '"error: \\(.error)"',
    "connect.error": '"could not connect: \\(.error)"',
    "msg": "empty",
    "chan": "empty",
    "CONTACT_MSG_RECV": r'src + (.name // .pubkey_prefix | clean | cyan) + ": " + (.text | clean)',
    "CHANNEL_MSG_RECV": r'src + (.channel_name // "#\(.channel_idx)" | clean | yellow) + " " + (.text | clean)',
    "RX_LOG_DATA": r'select(.payload_typename == "GRP_TXT") | src + (.chan_name // .chan_hash | clean | yellow) + " " + (.message // "(encrypted)" | clean) + " [snr \(.snr), path \(.path)]"',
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
    cmd = res.get("req", {}).get("cmd") or res.get("mc_event_name") or res.get("event")
    name = cmd
    if "error" in res:
        name = f"{cmd}.error" if f"{cmd}.error" in FORMATTERS else "error"
    fmt = FORMATTERS.get(name)
    try:
        if isinstance(fmt, str):
            fmt = FORMATTERS[name] = jq_formatter(fmt)
        out = fmt(res) if fmt else res
        if out != "":
            print (out)
    except Exception as e:   # ne jamais perdre un résultat
        print(f"formatter {name}: {e}")
        print(res)