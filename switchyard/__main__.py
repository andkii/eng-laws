"""python3 -m switchyard serve --config <file>"""
import argparse
import sys

from . import config as config_module
from .collector import Collector
from .web import serve


def main(argv=None):
    parser = argparse.ArgumentParser(prog="switchyard")
    commands = parser.add_subparsers(dest="command", required=True)
    serve_parser = commands.add_parser("serve", help="run the dashboard on 127.0.0.1")
    serve_parser.add_argument("--config", required=True, help="path of switchyard.toml")
    args = parser.parse_args(argv)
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
