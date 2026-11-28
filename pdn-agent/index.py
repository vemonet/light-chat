"""Index of the tools of the MCP servers of the agent in LanceDB, and the MCP server searching it.

`pdn-agent index`, also run by `pdn-agent serve` before the app starts, stores each tool with the embedding of its
description and of its annotation in the reference file (`annotations.py`), in a temporary folder that replaces the
index once checked. The vectors of the tools already indexed with the same text are reused. The embedding model runs
locally with fastembed. The app only reads the index, and opens it again when it is replaced.
"""

import asyncio
import fcntl
import logging
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import lancedb
import pyarrow as pa
from fastembed import TextEmbedding
from fastembed.common.model_description import ModelSource, PoolingType
from mcp.server.mcpserver import Context, MCPServer
from mcp_types import Tool

from annotations import Annotation, Annotations, describe_tool

logger = logging.getLogger(__name__)

TABLE = "tools"
# A new index replaces the previous one when it has at least this share of its tools
HEALTHY_RATIO = 0.8
# Embedding model, from its ONNX files on Hugging Face. It reads the first 512 tokens of a text
EMBEDDING_MODEL = "intfloat/multilingual-e5-small"
EMBEDDING_DIM = 384
# Not in the models fastembed knows: mean of the token embeddings, normalized, as in its model card
TextEmbedding.add_custom_model(
    EMBEDDING_MODEL,
    pooling=PoolingType.MEAN,
    normalization=True,
    sources=ModelSource(hf=EMBEDDING_MODEL),
    dim=EMBEDDING_DIM,
)
SCHEMA = pa.schema(
    [
        *(pa.field(c, pa.string()) for c in ("id", "server", "text")),
        pa.field("vector", pa.list_(pa.float32(), EMBEDDING_DIM)),
    ]
)


@dataclass
class Server:
    """MCP server with the tools it listed at startup"""

    url: str
    """Absolute, or relative to the URL of the app for its own server"""
    tools: list[Tool]


def index_text(server: str, tool: Tool, annotation: Annotation | None) -> str:
    """Text embedded for a tool: its descriptions, and the keywords and labels of the EDAM terms of its annotation.
    The description of the tool is last, the embedding model only reading the start of the long ones"""
    annotation = annotation or Annotation()
    terms = [*annotation.topics, *annotation.formats, *(p.data for p in [*annotation.inputs, *annotation.outputs])]
    keywords = dict.fromkeys([*annotation.keywords, *(t.label for t in terms)])
    lines = [f"{tool.name} ({server} MCP server)", tool.title, annotation.description, ", ".join(keywords)]
    return "\n".join(filter(None, [*lines, tool.description]))


class Embedder:
    """Embedding model run on the CPU of the app, downloaded to the cache folder the first time it is used"""

    def __init__(self, cache_dir: Path):
        self.cache_dir = cache_dir
        self.model: TextEmbedding | None = None
        # One load of the model, and one text batch at a time
        self.lock = threading.Lock()

    def embed(self, texts: list[str]) -> list[list[float]]:
        with self.lock:
            if self.model is None:
                self.model = TextEmbedding(EMBEDDING_MODEL, cache_dir=str(self.cache_dir))
            # Small batches: the memory used grows with the longest text of a batch
            return [vector.tolist() for vector in self.model.embed(texts, batch_size=4)]

    # E5 models expect a prefix on each text: `passage: ` for the texts searched, `query: ` for the searches
    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return await asyncio.to_thread(self.embed, [f"passage: {t}" for t in texts])

    async def embed_queries(self, queries: list[str]) -> list[list[float]]:
        return await asyncio.to_thread(self.embed, [f"query: {q}" for q in queries])


def sql_list(values: list[str]) -> str:
    """Quoted values of a SQL `IN` filter"""
    return ", ".join("'" + v.replace("'", "''") + "'" for v in values)


class ToolIndex:
    """Tools of MCP servers in a LanceDB table, with the embedding of their description and annotation"""

    def __init__(self, path: Path, embedder: Embedder, annotations: Annotations):
        self.path = path
        self.embedder = embedder
        # Annotations of the tools by server and tool name, from the reference file
        self.annotations = annotations
        # Servers by ID, set before building or searching the index
        self.servers: dict[str, Server] = {}
        self.table: lancedb.AsyncTable | None = None
        # Inode and modification time of the index folder when the table was opened, others once it is replaced
        self.opened: tuple[int, int] | None = None

    def annotation(self, server_id: str, tool: Tool) -> Annotation | None:
        return self.annotations.get(server_id, {}).get(tool.name)

    def describe(self, server_id: str, tool: Tool, base_url: str = "") -> dict[str, Any]:
        """Description of a tool, with the URL of its server resolved against the base URL"""
        url = urljoin(base_url, self.servers[server_id].url)
        return describe_tool(url, tool, self.annotation(server_id, tool))

    async def open(self) -> lancedb.AsyncTable | None:
        """Table of the index, None before the first `pdn-agent index`. Opened again when the folder of the index was
        replaced by a new one, the table opened before reading files that are gone"""
        try:
            stat = self.path.stat()
        except FileNotFoundError:
            return self.table
        if self.opened != (stat.st_ino, stat.st_mtime_ns):
            db = await lancedb.connect_async(self.path)
            self.table = await db.open_table(TABLE) if TABLE in await db.table_names() else None
            self.opened = (stat.st_ino, stat.st_mtime_ns)
        return self.table

    async def rows(self) -> dict[str, dict[str, Any]]:
        """Rows of the index by tool ID, none before the first indexing or when embedded by another model"""
        if not self.path.exists():
            return {}
        db = await lancedb.connect_async(self.path)
        if TABLE not in await db.table_names():
            return {}
        table = await db.open_table(TABLE)
        if (await table.schema()).field("vector").type.list_size != EMBEDDING_DIM:
            return {}
        return {r["id"]: r for r in await table.query().to_list()}

    async def build(self) -> bool:
        """Index the tools of the servers in a temporary folder next to the index, then replace the index with it if
        it is healthy: at least 80% of the tools of the index it replaces, e.g. not when a server with many tools is
        unavailable. Returns False when the index is kept as it was. An app reading the index is not interrupted"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # One run at a time, they share the temporary folder: e.g. `pdn-agent index` while `pdn-agent serve` starts.
        # Lock on a file next to the index, released when the file is closed or the process ends
        with self.path.with_name(f"{self.path.name}.lock").open("w") as lock:
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    await asyncio.sleep(0.5)
            return await self.swap()

    async def swap(self) -> bool:
        """Write the new index in the temporary folder and swap it with the index, see `build`"""
        tmp, old = (self.path.with_name(f"{self.path.name}-{suffix}") for suffix in ("tmp", "old"))
        # Folders left by an interrupted run
        for folder in (tmp, old):
            shutil.rmtree(folder, ignore_errors=True)
        previous = await self.rows()

        missing = [f"{sid}/{t.name}" for sid, s in self.servers.items() for t in s.tools if not self.annotation(sid, t)]
        if missing:
            logger.warning(f"{len(missing)} tools without annotation, add them with annotate.py: {', '.join(missing)}")
        # Server and text of the tools by ID. Embedded: the new tools and the ones whose text changed, e.g. after an
        # edit of the annotation. The others keep their vector
        texts = {
            f"{sid}/{t.name}": (sid, index_text(sid, t, self.annotation(sid, t)))
            for sid, server in self.servers.items()
            for t in server.tools
        }
        todo = [id for id, (_, text) in texts.items() if previous.get(id, {}).get("text") != text]
        embedded = await self.embedder.embed_documents([texts[id][1] for id in todo]) if todo else []
        vectors = dict(zip(todo, embedded, strict=True))
        data = [
            {"id": id, "server": sid, "text": text, "vector": vectors[id] if id in vectors else previous[id]["vector"]}
            for id, (sid, text) in texts.items()
        ]

        # New index written next to the current one, and counted from what was written
        db = await lancedb.connect_async(tmp)
        table = await db.create_table(TABLE, data=data or None, schema=SCHEMA)
        count = await table.count_rows()
        if count < HEALTHY_RATIO * len(previous):
            shutil.rmtree(tmp)
            logger.error(
                f"Index of {len(previous)} tools in {self.path} kept as it was: the new one only has {count} tools, "
                f"less than {HEALTHY_RATIO:.0%} of them"
            )
            return False
        # Swap the folders, the previous index is removed once the new one is in place
        if self.path.exists():
            self.path.rename(old)
        tmp.rename(self.path)
        shutil.rmtree(old, ignore_errors=True)
        logger.info(f"Indexed {count} tools in {self.path}, {len(todo)} embedded")
        return True

    async def search(self, queries: list[str], limit: int = 5, base_url: str = "") -> list[dict[str, Any]]:
        """Descriptions of the tools closest to each query among the ones of the connected servers, with a
        score. The hits of the queries follow each other, up to the limit for each query, and a tool found by several
        queries is returned once with its highest score"""
        table = await self.open()
        if table is None or not queries:
            return []
        servers = sql_list(list(self.servers))
        # Highest score of each tool found, by ID, in the order they are found
        scores: dict[str, float] = {}
        for vector in await self.embedder.embed_queries(queries):
            search = table.query().nearest_to(vector).distance_type("cosine")
            for row in await search.where(f"server IN ({servers})").select(["id"]).limit(limit).to_list():
                scores[row["id"]] = max(scores.get(row["id"], -1.0), round(1 - row["_distance"], 3))
        tools = {f"{sid}/{t.name}": (sid, t) for sid, server in self.servers.items() for t in server.tools}
        return [
            {**self.describe(sid, tool, base_url), "score": score}
            for id, score in scores.items()
            # Not the tools a server had when indexed and no longer lists
            for sid, tool in [tools.get(id) or (None, None)]
            if sid and tool
        ]


def index_server(index: ToolIndex) -> MCPServer:
    """MCP server with one tool, searching the tools of the other MCP servers in the index"""
    server = MCPServer(
        name="pdn-index",
        title="Pathogen Data Network index",
        instructions="Index of the tools of the MCP servers federated by the Pathogen Data Network agent, giving "
        "access to biological data on pathogens, genes, proteins, variants, expression studies and datasets. Use "
        "`search_resources` to find which server and tool to call for a need, then connect to the URL of its server.",
    )

    @server.tool()
    async def search_resources(input: list[str], ctx: Context, limit: int = 5) -> list[dict[str, Any]]:
        """Search the tools of MCP servers giving access to biological data resources.

        Args:
            input: What is searched, in natural language, one query per kind of data needed, e.g.
                ["antimicrobial resistance genes of bacterial isolates", "protein-protein interactions"]
            limit: Maximum number of results for each query

        Returns:
            The closest tools of each query, a tool found by several queries once: their name, description, input
            and output schemas, the `serverUrl` of their MCP server, a similarity `score` (the highest one when found
            by several queries), and EDAM terms for their `topics`, the `formats` they return and the `data` type of
            their `inputs` arguments and `outputs` fields.
        """
        request = ctx.request_context.request
        # Their own server is next to this one, also behind a reverse proxy
        return await index.search(input, limit, str(request.base_url) if request else "")

    return server
