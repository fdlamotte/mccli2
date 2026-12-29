import re

# how the CLI of the firmware words a failure
_CLI_ERROR = re.compile(r"Unknown command|unknown config|can't find|Error|ERR|Err\b|\?\?:|\(ERR")

# Error codes: reported as "error_code" in results, and used as process exit code by the json frontend
ERR_GENERIC = 1        # the command failed
ERR_USAGE = 2          # malformed request: invalid json, unknown command, bad parameters
ERR_NO_CONNECTION = 3  # no (such) connection
ERR_CONNECT = 4        # could not connect
ERR_NO_REPLY = 5       # the node did not answer (timeout, refused, not in ACL...)
ERR_DEVICE = 6         # the companion answered with an error

class CmdError(Exception):
    """A command failed; the kernel turns it into an error result."""
    def __init__(self, message="", code=ERR_GENERIC):
        super().__init__(message)
        self.code = code

def error_dict(e):
    """Error result of an exception: {"error": message, "error_code": code}."""
    return {"error": str(e) or type(e).__name__, "error_code": getattr(e, "code", ERR_GENERIC)}

def error_code(res):
    """Error code of a result (of the first failing one for a list of results), 0 if there is no error."""
    if isinstance(res, list):
        return next((c for c in map(error_code, res) if c), 0)
    return res.get("error_code", 0) if isinstance(res, dict) and "error" in res else 0

def cli_reply(reply):
    """`reply`, what a CLI answered, unless it says the command failed."""
    if _CLI_ERROR.match(reply):
        raise CmdError(reply, ERR_DEVICE)
    return reply