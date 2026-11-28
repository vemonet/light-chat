"""Command line of the agent, run from this folder with the environment variables of the app:

uv run --env-file .env pdn-agent serve --port 8083 --reload
uv run --env-file .env pdn-agent index

`serve` updates the index of the tools then starts the app, `index` only updates the index, also while the app runs.
"""

import argparse
import asyncio
import logging
import subprocess
import sys
from contextlib import AsyncExitStack
from pathlib import Path

import uvicorn
from light_chat_ui import setup_logging

logger = logging.getLogger(__name__)


async def index(output: Path | None) -> bool:
    """Index the tools of the local MCP server and of the remote ones that answer. False when the new index has too
    few tools, the previous one is then kept"""
    # Imported here, the workers of `serve` import the app themselves
    from app import connect_servers, tool_index

    if output:
        tool_index.path = output
    async with AsyncExitStack() as stack:
        tool_index.servers = await connect_servers(stack)
        return await tool_index.build()


def main() -> None:
    parser = argparse.ArgumentParser(prog="pdn-agent", description="Pathogen Data Network agent")
    commands = parser.add_subparsers(dest="command", required=True)

    index_cmd = commands.add_parser(
        "index",
        help="index the tools of the MCP servers, replacing the previous index if the new one is healthy",
    )
    index_cmd.add_argument("-o", "--output", type=Path, help="LanceDB folder of the index (default: data/lancedb)")

    serve_cmd = commands.add_parser("serve", help="index the tools of the MCP servers, then start the app")
    serve_cmd.add_argument("--host", default="127.0.0.1")
    serve_cmd.add_argument("--port", type=int, default=8000)
    serve_cmd.add_argument("--workers", type=int, help="worker processes (default: WEB_CONCURRENCY, or 1)")
    serve_cmd.add_argument("--reload", action="store_true", help="restart when the code changes")

    args = parser.parse_args()
    if args.command == "index":
        sys.exit(0 if asyncio.run(index(args.output)) else 1)

    # Index updated once before the workers start, by the `index` command in its own process: the embedding model
    # and the MCP sessions it opens are released with it. The app also starts when it fails
    if subprocess.run([sys.executable, __file__, "index"], check=False).returncode:
        setup_logging()
        logger.warning("Tools of the MCP servers not indexed, the app starts with the previous index")
    # `X-Forwarded-*` headers are trusted from the proxies of FORWARDED_ALLOW_IPS
    uvicorn.run("app:app", host=args.host, port=args.port, workers=args.workers, reload=args.reload)


if __name__ == "__main__":
    main()
