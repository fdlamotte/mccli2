import asyncio
import sys

import argparse

from . import backend_companion, commands, kernel, frontend_json, frontend_interactive
from .kernel import CmdError, MeshSession

async def main(argv):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("-d", "--device", dest="devices", action="append", default=[])
    parser.add_argument("-c", "--command", dest="json_string", default=None)
    parser.add_argument("-j", "--json", dest="json_stdin", action="store_true")

    args, argv = parser.parse_known_args(argv)

    try:
        sess = MeshSession()
        json_string = args.json_string if args.json_string else sys.stdin.read() if args.json_stdin else None
    
        if json_string is None:
            await frontend_interactive.start(sess, devices=args.devices)
        else:
            if args.devices:
                print(await frontend_json.start(sess, args.devices))
            print(await frontend_json.process(sess, json_string))
    except Exception as e:
        print(f"Error {e}")
    finally:
        await sess.shutdown()

def cli():
    asyncio.run(main(sys.argv[1:]))

if __name__ == "__main__":
    cli()
