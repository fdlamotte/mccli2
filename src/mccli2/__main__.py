import asyncio
import sys

import argparse

from . import commands, frontend_json, interactive
from .commands import session as session_commands
from .helpers import helpdoc
from .session import MeshSession

async def main(argv):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("-d", "--device", dest="devices", action="append", default=[])
    parser.add_argument("-c", "--command", dest="json_string", default=None)
    parser.add_argument("-j", "--json", dest="json_stdin", action="store_true")
    parser.add_argument("-S", "--scan", dest="scan", action="store_true")   # scan at startup, before connecting the devices
    init = parser.add_mutually_exclusive_group()   # the script run at startup (interactive mode)
    init.add_argument("-i", "--init", dest="init", default=None)   # this one rather than the init file
    init.add_argument("--no-init", dest="no_init", action="store_true")
    parser.add_argument("--makedoc", action="store_true")   # markdown documentation of the commands, then exit

    args, argv = parser.parse_known_args(argv)

    if args.makedoc:
        from .interactive import commands   # so that they are documented too
        print(helpdoc.makedoc(), end="")
        return 0

    code = 0
    try:
        sess = MeshSession()
        sess.startup_scan = args.scan
        json_string = args.json_string if args.json_string is not None else sys.stdin.read() if args.json_stdin else None
    
        if json_string is None:
            await interactive.begin(sess, args.devices, args.init, args.no_init)
        else:
            code = await frontend_json.begin(sess, args.devices)
            if not code:  # no commands on a session that is not the one asked for
                code = await frontend_json.process(sess, json_string)
    except Exception as e:
        print(f"Error {e}")
        code = 1
    finally:
        await sess.shutdown()
    return code

def cli():
    sys.exit(asyncio.run(main(sys.argv[1:])))

if __name__ == "__main__":
    cli()