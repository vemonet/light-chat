"""Annotate the tools of the MCP servers that are missing in the reference file `annotations.json`.

The file is kept in git: review and edit the terms picked by the model there. Tools already in the file are left as
they are, remove a tool from the file to annotate it again. Run from this folder:

    uv run --env-file .env annotate.py
"""

import asyncio
import logging
from contextlib import AsyncExitStack

from mcp_types import Tool
from pydantic_ai.models.openai import OpenAIChatModel

from annotations import Annotation, Annotator, dump_annotations, ground, load_annotations, load_edam
from app import connect_remote, mcp, provider, remote_toolsets, settings

logger = logging.getLogger("annotate")

# Number of tools annotated at the same time
CONCURRENCY = 8


async def main() -> None:
    annotations = load_annotations(settings.annotations_file)
    edam = await load_edam(settings.index_dir.parent / "EDAM.tsv")
    # Terms edited by hand in the file are only checked, not changed
    for server_id, tools in annotations.items():
        for name, annotation in tools.items():
            if ground(annotation, edam) != annotation:
                logger.warning(f"{server_id}/{name} has terms that are not in EDAM, or not with their EDAM label")

    model = OpenAIChatModel(settings.index_model or settings.models[0].name, provider=provider)
    annotator = Annotator(model, edam)
    semaphore = asyncio.Semaphore(CONCURRENCY)

    async def annotate(server_id: str, tool: Tool) -> Annotation | None:
        """Annotation of a tool, None with a warning when the model fails: the tool is annotated at the next run"""
        async with semaphore:
            try:
                return await annotator.annotate(server_id, tool)
            except Exception as e:  # noqa: BLE001 - a failed annotation only costs this tool
                logger.warning(f"Could not annotate the tool {server_id}/{tool.name}: {e!r}")
                return None

    async with AsyncExitStack() as stack:
        # Tools of the local server, and of the remote servers that answer
        servers = {mcp.name: await mcp.list_tools()}
        for ts in remote_toolsets:
            if (tools := await connect_remote(stack, ts)) is not None:
                servers[ts.id or ts.label] = tools

        for server_id, tools in servers.items():
            done = annotations.setdefault(server_id, {})
            missing = [t for t in tools if t.name not in done]
            results = await asyncio.gather(*(annotate(server_id, t) for t in missing))
            added = {t.name: a for t, a in zip(missing, results, strict=True) if a}
            done.update(added)
            # Written after each server, so its annotations are kept if a later server fails
            settings.annotations_file.write_text(dump_annotations(annotations), encoding="utf-8")
            removed = sorted(set(done) - {t.name for t in tools})
            failed = len(missing) - len(added)
            logger.info(
                f"{server_id}: {len(added)} tools added, {len(tools) - len(missing)} already in the file"
                + (f", {failed} failed" if failed else "")
                + (f", no longer on the server: {', '.join(removed)}" if removed else "")
            )


if __name__ == "__main__":
    asyncio.run(main())
