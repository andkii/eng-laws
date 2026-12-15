"""python3 -m switchyard serve --config <file> | mcp"""
import argparse
import sys

from . import config as config_module
from . import mcp
from .collector import Collector
from .web import serve


def main(argv=None):
    parser = argparse.ArgumentParser(prog="switchyard")
    commands = parser.add_subparsers(dest="command", required=True)
    serve_parser = commands.add_parser("serve", help="run the dashboard on 127.0.0.1")
    serve_parser.add_argument("--config", required=True, help="path of switchyard.toml")
    commands.add_parser("mcp", help="MCP server on stdio for a running serve (SWITCHYARD_URL, SWITCHYARD_TOKEN)")
    args = parser.parse_args(argv)
    if args.command == "mcp":
        mcp.main()
        return 0
    try:
        config = config_module.load(args.config)
    except config_module.ConfigError as err:
        print(f"switchyard: invalid config: {err}", file=sys.stderr)
        return 2
    try:
        serve(config, Collector(config))
    except OSError as err:
        print(f"switchyard: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
