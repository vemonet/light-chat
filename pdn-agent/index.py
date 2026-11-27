"""Index of the tools of the MCP servers of the agent in LanceDB, and the MCP server searching it.

At startup each tool is stored with the embedding of its description and of its annotation in the reference file
(`annotations.py`). Tools already indexed with the same text are skipped. The embedding model runs locally with
fastembed. With several worker processes, a file lock lets one of them index at a time.
"""

import asyncio
import fcntl
import logging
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
        # Servers by ID, set before building the index
        self.servers: dict[str, Server] = {}
        self.table: lancedb.AsyncTable | None = None

    def annotation(self, server_id: str, tool: Tool) -> Annotation | None:
        return self.annotations.get(server_id, {}).get(tool.name)

    def describe(self, server_id: str, tool: Tool, base_url: str = "") -> dict[str, Any]:
        """Description of a tool, with the URL of its server resolved against the base URL"""
        url = urljoin(base_url, self.servers[server_id].url)
        return describe_tool(url, tool, self.annotation(server_id, tool))

    async def build(self) -> None:
        """Bring the index up to date with the tools of the servers, one worker process of the app at a time: the
        first one embeds the tools, the others wait for it and find them indexed"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Lock on a file next to the index, released when the file is closed or the process ends
        with self.path.with_suffix(".lock").open("w") as lock:
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    await asyncio.sleep(0.5)
            await self.update()

    async def update(self) -> None:
        """Embed the tools of the servers that are new or whose text changed, and remove the ones the servers no
        longer have"""
        db = await lancedb.connect_async(self.path)
        if TABLE in await db.table_names():
            self.table = await db.open_table(TABLE)
            # Indexed with another embedding model: built again
            if (await self.table.schema()).field("vector").type.list_size != EMBEDDING_DIM:
                await db.drop_table(TABLE)
                self.table = None
        if self.table is None:
            columns = [
                *(pa.field(c, pa.string()) for c in ("id", "server", "text")),
                pa.field("vector", pa.list_(pa.float32(), EMBEDDING_DIM)),
            ]
            self.table = await db.create_table(TABLE, schema=pa.schema(columns))
        rows = await self.table.query().select(["id", "server", "text"]).to_list()
        indexed = {r["id"]: r for r in rows}

        # Text of the tools by server, embedded when it is new or changed, e.g. after an edit of the annotation
        texts = {
            sid: {t.name: index_text(sid, t, self.annotation(sid, t)) for t in server.tools}
            for sid, server in self.servers.items()
        }
        todo = {
            sid: {name: text for name, text in tools.items() if indexed.get(f"{sid}/{name}", {}).get("text") != text}
            for sid, tools in texts.items()
        }
        # Rows of the changed tools, and of the tools removed from a server (not the ones of an unavailable server)
        stale = [
            key
            for key, row in indexed.items()
            for name in [key.split("/", 1)[1]]
            if row["server"] in texts and (name not in texts[row["server"]] or name in todo[row["server"]])
        ]
        if stale:
            await self.table.delete(f"id IN ({sql_list(stale)})")

        missing = [f"{sid}/{t.name}" for sid, s in self.servers.items() for t in s.tools if not self.annotation(sid, t)]
        if missing:
            logger.warning(f"{len(missing)} tools without annotation, add them with annotate.py: {', '.join(missing)}")
        if not any(todo.values()):
            logger.info(f"Index of {sum(map(len, texts.values()))} tools up to date")
            return

        for server_id, tools in todo.items():
            if not tools:
                continue
            vectors = await self.embedder.embed_documents(list(tools.values()))
            data = [
                {"id": f"{server_id}/{name}", "server": server_id, "text": text, "vector": vector}
                for (name, text), vector in zip(tools.items(), vectors, strict=True)
            ]
            await self.table.add(data)
            logger.info(f"Indexed {len(data)} tools of the {server_id} MCP server")

    async def search(self, queries: list[str], limit: int = 5, base_url: str = "") -> list[dict[str, Any]]:
        """Descriptions of the tools closest to each query among the ones of the connected servers, with a
        score. The hits of the queries follow each other, up to the limit for each query, and a tool found by several
        queries is returned once with its highest score"""
        if self.table is None or not queries:
            return []
        servers = sql_list(list(self.servers))
        # Highest score of each tool found, by ID, in the order they are found
        scores: dict[str, float] = {}
        for vector in await self.embedder.embed_queries(queries):
            search = self.table.query().nearest_to(vector).distance_type("cosine")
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
