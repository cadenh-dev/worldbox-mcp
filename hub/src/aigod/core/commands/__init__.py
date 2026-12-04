"""Drop-in CLI subcommands.

A module in this package defines `register(subparsers)` and adds one or more
subparsers. The CLI imports every module in this package; `cli.py` is not edited.

The convention:

1. `register(subparsers)` adds a subparser for each command.
2. The subparser calls `set_defaults(handler=fn)`; `fn(args)` is the command body.
3. `main()` calls `args.handler(args)` and uses the return value as the exit code.
   `None` means 0.
4. Heavy or optional imports (extras such as `tts`) go inside the handler, never at
   module top level. A failing import at module top level takes down the whole CLI,
   including `--version`.

Example::

    def _hello(args):
        return 0

    def register(subparsers):
        parser = subparsers.add_parser("hello", help="say hello")
        parser.set_defaults(handler=_hello)
"""
