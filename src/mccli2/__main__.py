import asyncio
import sys

import argparse

from . import commands, frontend_json, frontend_interactive, backend_ble
from .kernel import CmdError, MeshSession

async def main(argv):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("-d", "--device", dest="device", default=None)
    parser.add_argument("-c", "--command", dest="json_string", default=None)

    args, argv = parser.parse_known_args(argv)

    try:
        if args.device:
            try:
                if args.json_string:
                    json_string = args.json_string
                else:
                    json_string = sys.stdin.read()
                sess = MeshSession()
                sess.add_connection(await backend_ble.connect(args.device), "main")
                print(await frontend_json.start(sess, json_string))
            finally:
                await sess.shutdown()
        else:
            await frontend_interactive.start(MeshSession())
            return
    except CmdError as e:
        print(frontend_json.dumps({"error": str(e)}))
        sys.exit(1)

asyncio.run(main(sys.argv[1:]))
