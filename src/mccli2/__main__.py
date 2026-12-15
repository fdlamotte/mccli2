import asyncio
import sys

import argparse

from . import commands, frontend_json, backend_ble
from .kernel import CmdError

async def main(argv):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("-d", "--device", dest="device", required=True)
    parser.add_argument("-c", "--command", dest="json_string", default=None)

    try:
        args, argv = parser.parse_known_args(argv)
    except SystemExit:
        raise CmdError("No device provided")

    mc = await backend_ble.connect(args.device)

    try:
        if args.json_string:
            json_string = args.json_string
        else:
            json_string = sys.stdin.read()
        print(json_string)
        print(await frontend_json.run(mc, json_string))          
    finally:
        await mc.disconnect()

asyncio.run(main(sys.argv[1:]))
