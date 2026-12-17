"""FastAPI app exposing the MCP server of the federated data ecosystem, an AG-UI agent using it, and a chat UI."""

import asyncio
import json
import logging
import os
import time
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from ag_ui.core import (
    BaseEvent,
    RunErrorEvent,
    TextMessageContentEvent,
    ToolCallArgsEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
)
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from light_chat_ui import chat_router, setup_logging
from light_chat_ui.mcp_apps import PROXIED_REQUEST, UIToolset, proxied_response, ui_meta
from mcp.server.context import CallNext, HandlerResult, ServerRequestContext
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import Tool
from pydantic import BaseModel, BeforeValidator, Field, SecretStr
from pydantic_ai import Agent, ModelRetry, RunContext, ToolReturn
from pydantic_ai.capabilities import ProcessHistory
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import ModelMessage, ModelRequest, UserPromptPart
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIChatModelSettings
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.toolsets import AbstractToolset, CombinedToolset, ToolsetTool
from pydantic_ai.ui.ag_ui import AGUIAdapter
from pydantic_settings import BaseSettings, NoDecode

from annotations import load_annotations
from index import Embedder, Server, ToolIndex, index_server
from mcp_servers import mcp
from prompt import SYSTEM_PROMPT
from skills import SKILLS, SKILLS_PROMPT

setup_logging()
# No first-run banner of Pydantic AI
os.environ["PYDANTIC_AI_NO_BANNER"] = "1"
# Without a line when the MCP session manager starts, the servers are listed once at startup
logging.getLogger("mcp.server.streamable_http_manager").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

# Comma-separated list in an environment variable, e.g. `a,b`, instead of the JSON parsed by default
CommaList = Annotated[
    list[str],
    NoDecode,
    BeforeValidator(lambda v: [i.strip() for i in v.split(",") if i.strip()] if isinstance(v, str) else v),
]


# Reasoning effort levels accepted by `OpenAIChatModelSettings.openai_reasoning_effort`
Effort = Literal["none", "minimal", "low", "medium", "high", "xhigh", "max"]


class Model(BaseModel):
    """Tool calling model, with the reasoning effort levels it supports, lowest first"""

    name: str
    effort: list[Effort] = []
    # Level used when the request has none, the middle one in the UI when unset
    default_effort: Effort | None = Field(None, serialization_alias="defaultEffort")


class McpServer(BaseModel):
    """MCP server used by the agent, with the metadata of its tools (MCP definition and EDAM terms), None
    when it did not answer at startup"""

    id: str
    url: str
    tools: list[dict[str, Any]] | None


class Info(BaseModel):
    """Models available for `/chat`, and the MCP servers of the agent"""

    models: list[Model]
    mcp_servers: list[McpServer] = Field(serialization_alias="mcpServers")


def parse_models(value: Any) -> Any:
    """Models from a JSON list (names or objects), or comma-separated names without effort levels"""
    if isinstance(value, str):
        value = json.loads(value) if value.lstrip().startswith("[") else [i for i in value.split(",") if i.strip()]
    return [{"name": m.strip()} if isinstance(m, str) else m for m in value]


class Settings(BaseSettings):
    """Configuration from environment variables, named as the fields in upper case, e.g. `MODELS`"""

    # OpenAI-compatible endpoint, with its tool calling models (the first is the default).
    # Effort levels and defaults from the `reasoning.supported_efforts` of https://openrouter.ai/api/v1/models
    openai_base_url: str = "https://openrouter.ai/api/v1"
    openai_api_key: SecretStr | None = None
    models: Annotated[list[Model], NoDecode, BeforeValidator(parse_models)] = [
        Model(name="deepseek/deepseek-v4.1-flash-1017", effort=["none", "low", "high", "max"], default_effort="low"),
        Model(name="mistralai/mistral-large-4-0", effort=["none", "high"], default_effort="high"),
        Model(
            name="anthropic/claude-haiku-5.5",
            effort=["none", "low", "medium", "high", "xhigh", "max"],
            default_effort="medium",
        ),
        Model(
            name="openai/gpt-6-luna",
            effort=["none", "low", "medium", "high", "xhigh", "max"],
            default_effort="medium",
        ),
    ]
    # Public hostnames of the app behind a reverse proxy (e.g. `pdn.example.org`)
    allowed_hosts: CommaList = []
    # JSONL file where each chat request is appended with its response
    log_file: Path = Path("data/pdn_agent_logs.jsonl")
    # JSONL file where each call to a tool of the local MCP server is appended with its result, from the agent or
    # from MCP clients on `/mcp`
    mcp_log_file: Path = Path("data/mcp_logs.jsonl")
    # JSONL file where each feedback sent from the chat UI is appended, with its conversation
    feedback_log_file: Path = Path("data/feedback_logs.jsonl")
    # Hide the MCP tools from the model until it finds them with the `search_tools` tool, instead of sending them all
    defer_tools: bool = True
    # Last messages of the user sent to the model with their answers and tool calls, the older ones are dropped
    history_turns: int = 10
    # LanceDB folder of the index of the tools of all MCP servers, written by `pdn-agent index`, also run when
    # `pdn-agent serve` starts, and searched by the MCP server on `/index/mcp`. The embedding model is downloaded
    # next to it, in `fastembed`
    index_dir: Path = Path("data/lancedb")
    # Reference file of the EDAM terms of the tools, kept in git and filled by `annotate.py`
    annotations_file: Path = Path("annotations.json")
    # Model writing the annotations of the tools in `annotate.py`, the first of `models` by default
    index_model: str | None = None


settings = Settings()
provider = OpenAIProvider(
    base_url=settings.openai_base_url,
    api_key=settings.openai_api_key.get_secret_value() if settings.openai_api_key else None,
)
# Public MCP servers, used as is
REMOTE_MCP_SERVERS = {
    "expasy": "https://chat.expasy.org/mcp/",
    "string": "https://mcp.string-db.org/",
    "brc-analytics": "https://brc-analytics.org/api/v1/mcp/",
    # "excalidraw": "https://mcp.excalidraw.com/mcp",
}
# URL of each MCP server by ID. The one of this app is relative like `chat`, resolved by the UI against the URL of
# `/info`
SERVER_URLS = {mcp.name: "mcp", **REMOTE_MCP_SERVERS}


class AppsToolset(UIToolset):
    """MCP server whose raw results are sent to the chat only for the tools showing a UI (MCP Apps)"""

    async def call_tool(
        self, name: str, tool_args: dict[str, Any], ctx: RunContext[Any], tool: ToolsetTool[Any]
    ) -> Any:
        result = await super().call_tool(name, tool_args, ctx, tool)
        return result if ui_meta(tool).get("resourceUri") else result.return_value


class IndexToolset(MCPToolset[Any]):
    """MCP server searching the index, the tools it finds are loaded for the model when deferred loading hides them"""

    async def call_tool(
        self, name: str, tool_args: dict[str, Any], ctx: RunContext[Any], tool: ToolsetTool[Any]
    ) -> Any:
        results = await super().call_tool(name, tool_args, ctx, tool)
        return ToolReturn(return_value=results, tools=[r["name"] for r in results])


# MCP server of this app, called in-process
local_toolset = AppsToolset(mcp, id=mcp.name)
remote_toolsets = [AppsToolset(url, id=id) for id, url in REMOTE_MCP_SERVERS.items()]
# Remote servers connected at startup, their sessions kept open for the app lifetime so runs do not reconnect
connected_remote: list[MCPToolset] = []
# Toolsets answering the MCP requests of widgets
ui_toolsets: list[UIToolset] = [local_toolset, *remote_toolsets]
# MCP server ID of each tool, shown by the chat in front of its name (those of remote servers are read when they
# connect). Local tools get the resource of their module instead, e.g. `ncbi` for `mcp_servers.ncbi.apps` (the SDK has
# no public access to the functions of the tools)
tool_servers = {
    t.name: t.fn.__module__.split(".")[1].removesuffix("_apps").replace("_", "-")
    for t in mcp._tool_manager.list_tools()
}
# Instructions of the MCP servers by ID, added to the system prompt (those of remote servers are read at startup)
server_instructions = {mcp.name: mcp.instructions} if mcp.instructions else {}
# Number of tools of each MCP server by ID, read at startup, None for the remote ones not answering then
server_tools: dict[str, int | None] = {}
# Index of the tools of all the servers, built by `pdn-agent index`, and the MCP server searching it
tool_index = ToolIndex(
    settings.index_dir,
    Embedder(settings.index_dir.parent / "fastembed"),
    load_annotations(settings.annotations_file),
)
index_mcp = index_server(tool_index)
# MCP server of the index, called in-process as the one of this app
index_toolset = IndexToolset(index_mcp, id=index_mcp.name)
index_tools = {t.name: index_mcp.name for t in index_mcp._tool_manager.list_tools()}
tool_servers.update(index_tools)


# Toolsets of the agent: the remote ones combined from the list filled at startup, read by each run, without the
# ExPASy tool named as the search of the index. Their tools are marked for deferred loading (tool search) if enabled,
# the search of the index is always sent to the model
remote_toolset = CombinedToolset(connected_remote).filtered(lambda _ctx, tool: tool.name not in index_tools)
toolsets: list[AbstractToolset[Any]] = [local_toolset, remote_toolset]
if settings.defer_tools:
    toolsets = [ts.defer_loading() for ts in toolsets]
toolsets.append(index_toolset)


@dataclass
class Deps:
    """Values of a run for the system prompt"""

    context: str
    """Context sent by the frontend (AG-UI `context`), e.g. the state of a widget edited by the user"""
    mcp_url: str
    """Public URL of the MCP server of this app"""


def keep_recent_turns(messages: list[ModelMessage]) -> list[ModelMessage]:
    """Last turns of a conversation (`HISTORY_TURNS`), run before each request to the model. A turn starts at a
    message of the user, so the tool calls kept always have their result"""
    starts = [
        i
        for i, m in enumerate(messages)
        if isinstance(m, ModelRequest) and any(isinstance(p, UserPromptPart) for p in m.parts)
    ]
    return messages[starts[-settings.history_turns] :] if len(starts) > settings.history_turns else messages


# Failed tool calls are sent back to the model a few times, e.g. to fix an invalid query. Long conversations are
# cut to their last turns
agent = Agent(
    toolsets=toolsets,
    deps_type=Deps,
    retries={"tools": 3},
    capabilities=[ProcessHistory(keep_recent_turns)],
)


@agent.instructions
def instructions(ctx: RunContext[Deps]) -> str:
    """One system prompt (some models reject several), with the skills, the instructions of the MCP servers, and the
    context sent by the frontend"""
    servers = "\n\n".join(f"## {id} MCP server\n\n{text}" for id, text in server_instructions.items())
    # Date and model of the run, and URLs of the connected MCP servers, for the provenance of the answers
    urls = {mcp.name: ctx.deps.mcp_url, **REMOTE_MCP_SERVERS}
    run = (
        f"Current date: {datetime.now(UTC):%Y-%m-%d}. You are the model `{ctx.model.model_name}`.\n"
        f"MCP servers of your tools: {', '.join(f'{id} ({urls[id]})' for id, n in server_tools.items() if n)}."
    )
    prompt = f"{SYSTEM_PROMPT}\n{run}\n\n{SKILLS_PROMPT}\n\n# Instructions of the MCP servers\n\n{servers}"
    return f"{prompt}\n\n{ctx.deps.context}" if ctx.deps.context else prompt


@agent.tool_plain
def load_skill(name: str) -> str:
    """Instructions of a skill listed in the system prompt, to read before doing the task it covers."""
    if name not in SKILLS:
        raise ModelRetry(f"Unknown skill {name}, available: {', '.join(SKILLS)}")
    return SKILLS[name].instructions


async def connect_remote(stack: AsyncExitStack, ts: MCPToolset) -> list[Tool] | None:
    """Open the session of a remote MCP server until the stack closes, keeping its tools and instructions. Returns its
    tools, or None and a warning if it is unavailable"""
    server_id = ts.id or ts.label
    try:
        async with asyncio.timeout(10):
            await stack.enter_async_context(ts)
            # Cached by the toolset while its session is open
            tools = await ts.list_tools()
    except Exception as e:  # noqa: BLE001 - an unavailable server only costs its tools
        logger.warning(f"MCP server {server_id} unavailable: {e!r}")
        return None
    # Not the tools named as one of this app, e.g. the search of the index
    tool_servers.update({t.name: server_id for t in tools if t.name not in tool_servers})
    if ts.instructions:
        server_instructions[server_id] = ts.instructions
    connected_remote.append(ts)
    return tools


def log_servers(kind: str, tools: dict[str, int]) -> None:
    """One line listing MCP servers with their number of tools, e.g. `pdn (12) · mygene (8)`"""
    servers = " · ".join(f"{id} ({n})" for id, n in tools.items())
    logger.info(f"{len(tools)} {kind} MCP servers, {sum(tools.values())} tools: {servers}")


async def connect_servers(stack: AsyncExitStack) -> dict[str, Server]:
    """Open the sessions of the remote MCP servers until the stack closes, and return the servers that answered with
    their tools, the local one first"""
    # One after the other: the MCP client must be closed by the task that opened it
    remote_tools = {ts.id or ts.label: await connect_remote(stack, ts) for ts in remote_toolsets}
    tools = {mcp.name: await mcp.list_tools()} | {id: t for id, t in remote_tools.items() if t is not None}
    server_tools.update({id: len(tools[id]) if id in tools else None for id in [mcp.name, *remote_tools]})
    log_servers("local", {mcp.name: len(tools[mcp.name])})
    log_servers("remote", {id: len(t) for id, t in tools.items() if id != mcp.name})
    # The URL of the local server is relative like `chat`, resolved against the URL of the app
    return {id: Server(SERVER_URLS[id], t) for id, t in tools.items()}


# The session managers of the MCP servers, and the sessions of the remote servers, run for the whole app lifetime
@asynccontextmanager
async def lifespan(_app: FastAPI):
    async with AsyncExitStack() as stack, mcp.session_manager.run(), index_mcp.session_manager.run():
        tool_index.servers = await connect_servers(stack)
        # The index is only read by the app: built by `pdn-agent serve` before it starts, and opened again when
        # `pdn-agent index` replaces it
        if await tool_index.open() is None:
            logger.warning(f"No index of the tools in {tool_index.path}, build it with `pdn-agent index`")
        yield


app = FastAPI(title="Pathogen Data Network agent", lifespan=lifespan)


def last_user_text(body: dict) -> str | None:
    """Text of the last user message of an AG-UI run input, the question of the run in the log"""
    message = next((m for m in reversed(body.get("messages") or []) if m.get("role") == "user"), None)
    content = (message or {}).get("content")
    if isinstance(content, list):
        content = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
    return content


def append_log(path: Path, entry: dict[str, Any]) -> None:
    """Append an entry as one line of a JSONL file, a warning if it cannot be written"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    except OSError as e:
        logger.warning(f"Could not write the log to {path}: {e!r}")


async def log_tool_calls(ctx: ServerRequestContext[Any, Any], call_next: CallNext) -> HandlerResult:
    """MCP server middleware appending each tool call, with its args and result, to the MCP log file"""
    if ctx.method != "tools/call":
        return await call_next(ctx)
    start = time.monotonic()
    timestamp = datetime.now(UTC).isoformat()
    result: HandlerResult = None
    error: str | None = None
    try:
        result = await call_next(ctx)
        return result
    except Exception as e:
        # Protocol errors (unknown tool, invalid params) are raised, failed tools return a result with `isError`
        error = repr(e)
        raise
    finally:
        params = ctx.params or {}
        client = ctx.session.client_params.client_info if ctx.session.client_params else None
        entry = {
            "timestamp": timestamp,
            "duration": round(time.monotonic() - start, 2),
            "tool": params.get("name"),
            "args": params.get("arguments"),
            "result": result.model_dump(mode="json", by_alias=True, exclude_none=True)
            if isinstance(result, BaseModel)
            else result,
            "error": error,
            "client": client.model_dump(mode="json", exclude_none=True) if client else None,
        }
        append_log(settings.mcp_log_file, entry)


mcp.middleware.append(log_tool_calls)
index_mcp.middleware.append(log_tool_calls)


async def tag_servers(events: AsyncIterator[BaseEvent]) -> AsyncIterator[BaseEvent]:
    """Add the MCP server of each tool call to the metadata of its start event, shown by the chat"""
    async for e in events:
        if isinstance(e, ToolCallStartEvent) and (server := tool_servers.get(e.tool_call_name)):
            e.metadata = {**(e.metadata or {}), "server": server}
        yield e


async def log_run(
    events: AsyncIterator[BaseEvent], model: str, effort: str | None, question: str | None, messages: list[Any]
) -> AsyncIterator[BaseEvent]:
    """Pass the events through, and append the request (model, effort, question, message history) with the answer
    and tool calls of the run to the log file once it ends, also when it fails or the client disconnects"""
    start = time.monotonic()
    answer, error = "", None
    tool_calls: dict[str, dict[str, Any]] = {}
    try:
        async for e in events:
            if isinstance(e, TextMessageContentEvent):
                answer += e.delta
            elif isinstance(e, ToolCallStartEvent):
                tool_calls[e.tool_call_id] = {"name": e.tool_call_name, "args": "", "result": None}
            elif isinstance(e, ToolCallArgsEvent) and e.tool_call_id in tool_calls:
                tool_calls[e.tool_call_id]["args"] += e.delta
            elif isinstance(e, ToolCallResultEvent) and e.tool_call_id in tool_calls:
                tool_calls[e.tool_call_id]["result"] = e.content
            elif isinstance(e, RunErrorEvent):
                error = e.message
            yield e
    finally:
        entry = {
            "timestamp": datetime.now(UTC).isoformat(),
            "duration": round(time.monotonic() - start, 2),
            "model": model,
            "effort": effort,
            "question": question,
            # Full history sent by the client, the question being its last user message
            "messages": messages,
            "answer": answer,
            "tool_calls": list(tool_calls.values()),
            "error": error,
        }
        append_log(settings.log_file, entry)


@app.post("/chat")
async def chat(request: Request) -> Response:
    """AG-UI endpoint streaming the agent response, with the model and effort picked in `forwardedProps`."""
    body = await request.json()  # cached, the adapter reads the body again
    forwarded = body.get("forwardedProps") or {}
    # MCP request from a widget, e.g. reading its UI resource or calling a tool of its server
    if PROXIED_REQUEST in forwarded:
        return await proxied_response(body, ui_toolsets)
    model = forwarded.get("model") or settings.models[0].name
    config = next((m for m in settings.models if m.name == model), None)
    if config is None:
        raise HTTPException(400, f"Unknown model {model}, available: {', '.join(m.name for m in settings.models)}")
    # Reasoning effort among the levels of the model, none sent when it has no levels
    effort = forwarded.get("effort") or config.default_effort
    # The level of the model matching the request, typed as an effort level
    level = next((e for e in config.effort if e == effort), None)
    if effort and level is None:
        raise HTTPException(400, f"Unknown effort {effort} for {model}, available: {', '.join(config.effort)}")
    model_settings = OpenAIChatModelSettings(openai_reasoning_effort=level) if level else None
    context = "\n\n".join(f"{c['description']}:\n{c['value']}" for c in body.get("context") or [])
    adapter = await AGUIAdapter[Deps, str].from_request(request, agent=agent)
    chat_model = OpenAIChatModel(model, provider=provider, settings=model_settings)
    # The MCP server is next to this endpoint, also behind a reverse proxy
    deps = Deps(context=context, mcp_url=f"{request.base_url}mcp")
    events = tag_servers(adapter.run_stream(model=chat_model, deps=deps))
    events = log_run(events, model, level, last_user_text(body), body.get("messages") or [])
    return adapter.streaming_response(events)


class Feedback(BaseModel):
    """Rating of an answer with the comment of the user, sent by the chat UI (`onFeedback` of light-chat)"""

    rating: Literal["up", "down"]
    comment: str = ""
    conversation_id: str | None = Field(None, alias="conversationId")
    # Model and effort of the last message sent in the conversation
    model: str | None = None
    effort: str | None = None
    # Rated answer, and the whole conversation it is part of, as light-chat messages (`id`, `role`, `parts`...)
    message: dict[str, Any]
    messages: list[dict[str, Any]]


@app.post("/feedback", status_code=204)
async def feedback(body: Feedback) -> None:
    """Append the feedback of a user on an answer, with the whole conversation, to the feedback log file"""
    append_log(settings.feedback_log_file, {"timestamp": datetime.now(UTC).isoformat(), **body.model_dump()})


@app.get("/favicon.ico", include_in_schema=False)
async def favicon() -> FileResponse:
    return FileResponse(Path(__file__).parent / "static" / "favicon.png", media_type="image/png")


@app.get("/info")
async def info() -> Info:
    """Models available for `/chat` with their effort levels, and the MCP servers of the agent with their tools as
    read at startup (no request to the remote servers, also used as healthcheck). Each tool has its MCP definition
    (description, input and output schemas) and the EDAM terms of its annotation"""
    servers = [
        McpServer(
            id=id,
            url=SERVER_URLS[id],
            tools=[tool_index.describe(id, t) for t in tool_index.servers[id].tools]
            if id in tool_index.servers
            else None,
        )
        for id in server_tools
    ]
    return Info(models=settings.models, mcp_servers=servers)


# Chat UI at `/`, the model and effort picked in the settings are sent in `forwardedProps`
app.include_router(
    chat_router(
        path="/",
        # Relative to the page, so it works behind a reverse proxy serving the app under a prefix
        url="chat",
        title="Pathogen Data Network agent",
        favicon="favicon.ico",
        # Thumbs up/down under the answers, posted with a comment and the conversation to `/feedback`
        feedback_url="feedback",
        settings={"models": [m.model_dump(by_alias=True, exclude_none=True) for m in settings.models]},
        # MCP servers with their number of tools, listed from a button in the toolbar
        mcpServers="info",
        themeSwitch=True,
        welcome=(
            "## Ask about pathogens, genes, proteins and datasets\nThe agent federates the Pathogen Data Network, "
            "NCBI, UniProt, MyGene, MyVariant, GEO, PubMed, the NIAID Data Ecosystem, BRC Analytics, STRING and "
            "ExPASy. Ask for the provenance of an answer to get its methods, and a script to reproduce it."
        ),
        placeholder="Ask a question",
        # Short questions, together they call every MCP server and most widgets
        examples=[
            "Plot how the main SARS-CoV-2 spike mutations rose and fell in Switzerland over 2024",
            "Where do mpox clade Ib sequences come from, and which mutations do they carry?",
            "Which antibiotic resistance genes are found in Klebsiella pneumoniae, E. coli and Salmonella isolates?",
            "Find public datasets on carbapenem-resistant bacteria",
            "Which genome assemblies and analysis workflows are available for Brucella abortus?",
            "Find gene expression studies of E. coli exposed to ciprofloxacin",
            "What does the CFTR gene do, and what is its most common cystic fibrosis variant?",
            "Show the 3D structure of hemoglobin beta and where the sickle cell mutation is",
            "Which proteins interact with TP53, and in which pathways?",
            "Compare insulin across mammals and show the human sequence",
        ],
    )
)
# The MCP SDK only accepts localhost Host and Origin headers (DNS rebinding protection), and answers
# "Invalid Host header" to requests forwarded by a reverse proxy: the public hostnames are added to the allowed ones
local_hosts = ["127.0.0.1", "localhost", "[::1]"]
transport_security = TransportSecuritySettings(
    allowed_hosts=[f"{h}:*" for h in local_hosts] + settings.allowed_hosts,
    allowed_origins=[f"http://{h}:*" for h in local_hosts]
    + [f"{scheme}://{h}" for h in settings.allowed_hosts for scheme in ("https", "http")],
)
# MCP server of the app at `/mcp`, its route added to the app instead of mounting it under a prefix
mcp_app = mcp.streamable_http_app(stateless_http=True, json_response=True, transport_security=transport_security)
app.router.routes.extend(mcp_app.routes)
# MCP server searching the index of the tools at `/index/mcp`
index_app = index_mcp.streamable_http_app(
    streamable_http_path="/index/mcp", stateless_http=True, json_response=True, transport_security=transport_security
)
app.router.routes.extend(index_app.routes)
