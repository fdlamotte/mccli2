"""What a registered command tells about itself: parameters, usage, summary, short options."""
import inspect

def user_params(cmd):
    """The parameters a person fills, by position or option (keyword-only ones are not among them)."""
    params = list(inspect.signature(cmd).parameters.values())[bool(cmd.on) + bool(cmd.session):]
    return [p for p in params if p.kind != p.KEYWORD_ONLY]

def usage(cmd):
    parts = [cmd.name]
    for p in user_params(cmd):
        parts.append(f"<{p.name}>" if p.default is inspect.Parameter.empty else f"[{p.name}={p.default}]")
    return " ".join(parts)

def summary(cmd):
    """First line of a command's docstring ("" if it has none)."""
    doc = inspect.getdoc(cmd)
    return doc.splitlines()[0] if doc else ""

def short_options(cmd):
    return {**{p.name: p.name for p in user_params(cmd) if len(p.name) == 1}, **cmd.shorts}
