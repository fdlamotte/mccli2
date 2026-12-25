import jq, json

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

PRELUDE = 'def src: "[\\(.source)] "; '

FORMATTERS = {
    "help": format_help,                        # already exists
    "scan": 'src + .res | to_entries[] | "\\(.key): \\(.value | keys | join(", "))"',
    "connect": 'src + "connected to \\(.connected)"'
           ' + if .gateway then " via \\(.gateway)" else "" end'
           ' + if .login.no_login then " (no login: \\(.login.no_login))" else "" end',
}

def jq_formatter(script):
    """Renvoie une fonction res -> str à partir d'un script jq."""
    program = jq.compile(PRELUDE + script)   # ValueError si le script est invalide

    def fmt(res):
        return "\n".join(
            v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
            for v in program.input_value(res).all())

    return fmt

def display_result(res):
    name = res.get("req", {}).get("cmd")
    fmt = None if "error" in res else FORMATTERS.get(name)
    try:
        if isinstance(fmt, str):
            fmt = FORMATTERS[name] = jq_formatter(fmt)
        print(fmt(res) if fmt else res)
    except Exception as e:   # ne jamais perdre un résultat
        print(f"formatter {name}: {e}")
        print(res)