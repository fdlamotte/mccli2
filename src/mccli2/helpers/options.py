"""The words of a typed command, turned into its parameters."""
import inspect

from .introspect import user_params, takes_rest

def cast_value(p, val):
    if p and isinstance(p.default, bool):
        if isinstance(val, bool):
            return val
        if val.lower() not in ("true", "1", "yes", "on", "false", "0", "no", "off", ""):
            raise ValueError(f"{p.name} is true or false, not {val}")
        return val.lower() in ("true", "1", "yes", "on")
    return type(p.default)(val) if p and isinstance(p.default, (int, float)) else val

def make_opts(cmd, args, dashed):
    """(positional words, {parameter: value} of the options). `dashed`: for each word, whether it may be an option."""
    opts, pos_args = {}, []
    signature = inspect.signature(cmd).parameters
    for i, a in enumerate(args):
        if not dashed[i] or a == "-":
            slots = [p for p in user_params(cmd) if p.name not in opts]   # the positionals no option has filled
            if takes_rest(cmd) and len(pos_args) >= len(slots):   # the rest is not ours, dashes included
                return pos_args + args[i:], opts
            pos_args.append(a)
            continue
        if a.startswith("--"):
            n, given, val = a[2:].partition("=")
            glue = "="
        else:
            n, val = cmd.shorts.get(a[1], a[1]), a[2:]
            given, glue = val, ""
        p = signature.get(n)
        if not given:
            if p and isinstance(p.default, bool):
                val = True
            elif p and i + 1 < len(args) and not dashed[i + 1]:
                # that word was meant for the option
                raise ValueError(f"{a} takes its value glued to it: {a}{glue}VALUE")
        opts[n] = cast_value(p, val)
    return pos_args, opts

def make_params(cmd, args, opts, conn):
    params = {}
    if cmd.on:
        params["conn"] = conn

    remain = list(args)
    for p in user_params(cmd):   # each word goes to the next parameter no option has filled
        if remain and p.name not in opts:
            params[p.name] = cast_value(p, remain.pop(0))
    if remain:   # for the command that asks for them, with a keyword-only `remain` parameter
        if "remain" not in inspect.signature(cmd).parameters:
            raise ValueError(f"unexpected arguments: {' '.join(remain)}")
        params["remain"] = remain
    return params
