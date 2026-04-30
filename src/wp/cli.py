"""Single-binary entrypoint: `python -m wp.cli {bot|parser|processor|delivery}`."""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


def _run_bot() -> None:
    from . import discord_bot

    asyncio.run(discord_bot.run())


def _run_parser() -> None:
    from . import log_parser

    asyncio.run(log_parser.run())


def _run_processor() -> None:
    from . import processor

    asyncio.run(processor.run())


def _run_delivery() -> None:
    from . import delivery_worker

    asyncio.run(delivery_worker.run())


COMMANDS = {
    "bot": _run_bot,
    "parser": _run_parser,
    "processor": _run_processor,
    "delivery": _run_delivery,
}


def main(argv: list[str] | None = None) -> int:
    _setup_logging()
    p = argparse.ArgumentParser(prog="wp", description="Welcome Pack services")
    p.add_argument("command", choices=sorted(COMMANDS.keys()))
    args = p.parse_args(argv)
    try:
        COMMANDS[args.command]()
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
