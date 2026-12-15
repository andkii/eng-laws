"""switchyard serve | mcp | init | doctor | url | service install   (design section 9.6)"""
import argparse
import sys

from . import config as config_module
from . import doctor, endpoint, init, mcp, service
from .collector import Collector
from .web import serve


def main(argv=None):
    parser = argparse.ArgumentParser(prog="switchyard")
    commands = parser.add_subparsers(dest="command", required=True)
    config_help = f"path of switchyard.toml (default {config_module.DEFAULT_PATH})"
    for name, text in (("serve", "run the dashboard on 127.0.0.1"),
                       ("mcp", "MCP server on stdio for a running serve"),
                       ("init", "write a new config from a few questions"),
                       ("doctor", "check what Switchyard needs, one line each"),
                       ("url", "print the page's URL with the token, for a new browser")):
        commands.add_parser(name, help=text).add_argument("--config", default=config_module.DEFAULT_PATH, help=config_help)
    service_parser = commands.add_parser("service", help="write a systemd user service (action: install)")
    service_parser.add_argument("action", choices=["install"])
    service_parser.add_argument("--config", default=config_module.DEFAULT_PATH, help=config_help)
    args = parser.parse_args(argv)

    if args.command == "mcp":
        mcp.config_path = args.config
        mcp.main()
        return 0
    if args.command == "init":
        return init.run(args.config)
    if args.command == "doctor":
        return doctor.run(args.config)
    if args.command == "service":
        return service.install(args.config)
    try:
        config = config_module.load(args.config)
    except config_module.ConfigError as err:
        print(f"switchyard: invalid config: {err}", file=sys.stderr)
        return 2
    if args.command == "url":
        kept = endpoint.read(config.server.state_dir)
        if not kept:
            print(f"switchyard: no endpoint file at {endpoint.path(config.server.state_dir)}: start switchyard serve",
                  file=sys.stderr)
            return 1
        print(f"{kept['url']}/#{kept['token']}")
        return 0
    try:
        serve(config, Collector(config))
    except OSError as err:
        print(f"switchyard: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
