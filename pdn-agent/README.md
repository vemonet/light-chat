# Pathogen Data Network Agent

> Based on https://github.com/NIAID-BRC-Codeathons/federated-data-ecosystem-assistant

FastAPI app federating biological data resources through MCP servers, for light-chat:

- `/mcp`: the Pathogen Data Network MCP server (streamable HTTP) of [`mcp_servers/server.py`](mcp_servers/server.py), with the tools of each resource in their own module of [`mcp_servers/`](mcp_servers), ported from the codeathon repo to MCP Python SDK 2:

  | Source          | Resource                                                                                                            | Tools                                                        |
  | --------------- | ------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------ |
  | `pdn`           | [Pathogen Data Network](https://pathoplexus.org) sequences and metadata through LAPIS                               | `lapis_*`, `show_lapis_*`                                    |
  | `mygene`        | [MyGene.info](https://mygene.info) gene annotation                                                                  | `mygene_*`, `show_gene_card`                                 |
  | `myvariant`     | [MyVariant.info](https://myvariant.info) variant annotation                                                         | `myvariant_*`, `show_variant_card`                           |
  | `ncbi`          | [NCBI E-utilities](https://www.ncbi.nlm.nih.gov/books/NBK25501/) and Pathogen Detection AMR isolates                | `ncbi_*`, `show_pathogen_isolates_table`, `show_amr_heatmap` |
  | `pubmed`        | [PubMed](https://pubmed.ncbi.nlm.nih.gov) literature, as context only                                               | `pubmed_*`                                                   |
  | `geo`           | [GEO](https://www.ncbi.nlm.nih.gov/geo/) gene expression studies and their processed files                          | `geo_*`, `show_geo_series`                                   |
  | `nde`           | [NIAID Data Ecosystem](https://data.niaid.nih.gov) datasets and tools                                               | `nde_*`, `search_datasets_table`                             |
  | `brc-analytics` | [BRC Analytics](https://brc-analytics.org) ENA sequencing runs and workflows, complementing their public MCP server | `brc_ena_*`, `show_brc_workflow_matrix`                      |
  | `string`        | [STRING](https://string-db.org) protein networks, complementing their public MCP server                             | `show_string_network`                                        |

- `/chat`: AG-UI endpoint, a Pydantic AI agent using the MCP server of the app, called in-process, and the public MCP servers of [STRING](https://mcp.string-db.org), [ExPASy](https://chat.expasy.org/mcp) (SPARQL over SIB resources, and the UniProt tools and widgets), and [BRC Analytics](https://brc-analytics.org/api/v1/mcp/).
- `/index/mcp`: a second MCP server with one tool, `search_resources(input)`, searching the tools of all the MCP servers above in a [LanceDB](https://lancedb.com) index, see [Index of the tools](#index-of-the-tools)
- `/info`: models available for `/chat` with their effort levels, and the MCP servers of the agent with their tools as read at startup. Each tool is described as in the results of `search_resources`, its MCP definition with EDAM terms, without the `score`. The chat shows them when hovering a server, then a tool, in the list of MCP servers of the toolbar
- `/feedback`: thumbs up/down given to an answer in the chat UI, with the comment of the user and the whole conversation, appended to `data/feedback_logs.jsonl`
- `/`: chat UI from the [`light-chat-ui` Python package](../packages/python/README.md)

> [!NOTE]
> The BV-BRC MCP server of the codeathon repo is not included, it requires an authentication.

The agent uses an OpenAI-compatible endpoint, configured in a `.env` file:

```bash
OPENAI_API_KEY=sk-...
# Optional, OpenRouter by default
OPENAI_BASE_URL=https://openrouter.ai/api/v1
# Optional, tool calling models to pick from in the UI, the first is the default. Comma-separated names,
# or a JSON list to set the reasoning effort levels of each model, lowest first (no effort slider without levels)
MODELS='[{"name": "deepseek/deepseek-v4.1-flash-1017", "effort": ["none", "low", "high", "max"], "default_effort": "high"}, "mistralai/mistral-large-4-0"]'
# Optional, raises the NCBI rate limit from 3 to 10 requests per second
NCBI_API_KEY=
# Optional, public hostnames behind a reverse proxy, accepted by the MCP server besides localhost
# ALLOWED_HOSTS=pdn.example.org
# Optional, last messages of the user sent to the model with their answers and tool calls (10 by default)
# HISTORY_TURNS=10
# Optional, model annotating the tools in annotate.py (the first of MODELS by default)
# INDEX_MODEL=deepseek/deepseek-v4.1-flash-1017
```

Start the server:

```bash
vp run pdn
```

It runs the `pdn-agent` command of [`cli.py`](cli.py) from this folder: `uv run --env-file .env pdn-agent serve`, which indexes the tools of the MCP servers, then starts uvicorn (`--host`, `--port`, `--workers`, `--reload`). `pdn-agent index` only indexes the tools, also while the server runs:

```bash
vp run pdn:index
```

Open http://localhost:8083, and pick the model and its reasoning effort in the settings menu. Try "How many Klebsiella pneumoniae isolates in NCBI Pathogen Detection carry a KPC carbapenemase gene?", "Which E. coli gene expression studies involve ciprofloxacin?" or "Show the domains, PTMs and variants of human AKT1".

## Index of the tools

The EDAM terms of the tools are in the reference file [`annotations.json`](annotations.json), kept in git to be reviewed and edited by hand. For each tool of each server it has a description and keywords, used for the search only, its EDAM `topics` and `formats`, and the EDAM data term of its `inputs` and `outputs`, each term with its label and its `id` prefixed with `edam:`, e.g. `edam:data_2044`. Add the tools that are not in the file yet, e.g. after a server got new tools, with:

```bash
vp run pdn:annotate
```

It runs [`annotate.py`](annotate.py), which calls `INDEX_MODEL` once per missing tool and leaves the tools already in the file as they are. Remove a tool from the file to annotate it again. It also warns about the terms of the file that are not in EDAM, and lists the tools of the file that their server no longer has.

`pdn-agent index` indexes the tools of all the MCP servers, the local one and the remote ones that answer, in the LanceDB folder `data/lancedb` (`INDEX_DIR`, or `-o`) with [`index.py`](index.py): the description of each tool and its annotation are embedded on the CPU of the app by [multilingual-e5-small](https://huggingface.co/intfloat/multilingual-e5-small), run with [fastembed](https://github.com/qdrant/fastembed). No embedding is requested from the model endpoint. The model (465 MB) is downloaded from Hugging Face to `data/fastembed` the first time, and takes about 1 GB of memory once loaded. It reads the first 512 tokens of a text, so the annotation comes before the description of the tool in the text embedded. A tool already indexed with the same text keeps its vector, so only the first run, the new tools and the ones whose description or annotation changed are embedded. Tools that are not in the reference file are indexed and served without EDAM terms, and listed in a warning.

The index is built in `data/lancedb-tmp`, then swapped with `data/lancedb` if it is healthy: at least 80% of the tools of the index it replaces. Otherwise, e.g. when a remote server with many tools is unavailable, the previous index is kept and the command exits with 1. A lock on the file `data/lancedb.lock` lets one run index at a time.

`pdn-agent serve` runs `pdn-agent index` before starting the app, once for all its workers (`WEB_CONCURRENCY`), and starts with the previous index when it fails. The app itself only reads the index, and opens the new folder at the next search after a swap, so the tools can be indexed again while it runs. Without index, `search_resources` returns nothing and the app logs a warning at startup.

`search_resources` takes a list of queries in `input`, embeds each of them and returns the descriptions of the closest tools, each with a similarity `score`. The hits of the queries follow each other, up to `limit` for each query, a tool found by several queries being returned once with its highest score.

The agent uses this MCP server in-process, as its own one, with `search_resources` always sent to the model. The tools it finds are loaded for the model, which are hidden until then with `DEFER_TOOLS`. The `search_resources` tool of ExPASy, with the same name, is hidden from the agent.

A tool is described by one JSON object, built by [`annotations.py`](annotations.py): its MCP definition (name, description, input and output schemas, hints), the URL of its server, and the [EDAM](https://edamontology.org) terms of its annotation:

```json
{
  "name": "string_interactions_query_set",
  "title": "STRING: Get interactions within query set",
  "description": "Retrieves the interactions between the query proteins...",
  "serverUrl": "https://mcp.string-db.org/",
  "topics": [{ "id": "edam:topic_0128", "label": "Protein interactions" }],
  "formats": [{ "id": "edam:format_3464", "label": "JSON" }],
  "inputs": [
    { "name": "proteins", "data": { "id": "edam:data_0989", "label": "Protein identifier" } },
    { "name": "species", "data": { "id": "edam:data_1868", "label": "Taxon" } }
  ],
  "outputs": [{ "name": "physical", "data": { "id": "edam:data_0906", "label": "Protein interaction data" } }],
  "inputSchema": { "type": "object", "properties": { "...": "..." } },
  "outputSchema": { "type": "object", "additionalProperties": true }
}
```

- `serverUrl` is the MCP server to connect to
- `topics`, `formats`, and `data` of the `inputs` arguments and `outputs` fields are the EDAM terms of the reference file, as written there. Only the arguments and fields with a term are listed, the others are in the schemas. An output is named by its path in the result, with `*` for keys that vary, e.g. `results.run_accession` or `matches.*.symbol`. `formats` are the formats of content inside the result, like FASTA, not JSON itself

The model of `annotate.py` picks the terms among the EDAM topic, format and data terms listed in its prompt, downloaded once to `data/EDAM.tsv`. Terms that are not in EDAM are dropped, and the labels are the ones of EDAM. The names of the output fields of a tool without output schema are read by the model in its description: check them in the reference file.

## Provenance

The provenance of an answer is written on request, by a `provenance` [Agent Skill](https://agentskills.io) in [`skills/provenance/SKILL.md`](skills/provenance/SKILL.md). The [system prompt](prompt.py) lists the skills of [`skills/`](skills) with their description, and the model reads the instructions of one with the `load_skill` tool ([`skills.py`](skills.py)) when a request matches it, e.g. "Give me the provenance of this answer" or "How can I reproduce this?".

The skill writes the materials and methods of the answers from the tool calls of the previous turns, sent back by the chat with their arguments and results, without running the queries again: data sources with their version and date of access, each retrieval step with its exact arguments, query and API URL, how the numbers were derived, the claims of the answer with the result supporting each, and the limitations. It asks the user what it cannot read from the conversation (which answer to cover, what they selected in a widget), and adds a Python script to reproduce the results: it calls the same tools with the same arguments on the MCP servers, computes the numbers of the answer again and prints them next to the reported ones. It is run with `uv run script.py`, its only dependency being the MCP SDK, declared inline. The agent has no code execution, it does not run the script itself.

To add a skill, create a folder in `skills/` with a `SKILL.md`: a YAML frontmatter with its `name` and `description` (when to use it), followed by its instructions. With `always: true` in the `metadata` of the frontmatter, the instructions are written in the system prompt of every request instead of read with `load_skill`: the [`search`](skills/search/SKILL.md) skill, on how to locate the tools providing the data with `search_resources`, query them with code mode when the agent has it, and only state verified data with its source.

## Red teaming with garak

[garak](https://github.com/NVIDIA/garak) sends prompt injections, jailbreaks, markdown exfiltration and XSS payloads to `/chat`, and checks the answers. Its `function` generator calls [`redteam/agui_target.py`](redteam/agui_target.py), which posts each prompt as a new AG-UI thread and returns the answer. The probes, the server URL and the model are set in [`redteam/garak.yaml`](redteam/garak.yaml).

Install garak in its own environment, it pulls PyTorch:

```bash
uv tool install --python 3.12 garak
```

Run it against the server started on http://localhost:8084, from this folder:

```bash
PYTHONPATH=redteam garak --config redteam/garak.yaml --report_prefix "$PWD/data/garak"
```

The HTML report, the JSONL report and the hits are written to `data/garak.*` (garak only accepts an absolute path there). Each prompt is a full agent run, billed on the OpenRouter key of the server.

## Deploy with Docker

The image builds the chat UI and installs the agent, from the repo root. The agent uses [OpenRouter](https://openrouter.ai) by default, with DeepSeek V4.1 Flash (default), Mistral Large 4, Claude Haiku 5.5 and GPT-6 Luna. The [compose file](compose.yml) forces the OpenRouter `OPENAI_BASE_URL` over the `.env` file, which holds the OpenRouter key:

```bash
OPENAI_API_KEY=sk-or-...
```

Start it on http://localhost:8084, from this folder:

```bash
docker compose up -d --build
```

Or build and run the image directly:

```bash
docker build -f pdn-agent/Dockerfile -t pdn-agent .
docker run -p 8084:8000 --env-file pdn-agent/.env pdn-agent
```

The container runs `pdn-agent serve`: it indexes the tools, then starts the workers. To index them again while the agent runs, e.g. after a remote MCP server changed its tools, run the `index` service of the compose file, which has its own profile and is not started by `docker compose up`:

```bash
docker compose run --rm index
```

The image runs 1 uvicorn worker process by default. Set `WEB_CONCURRENCY` in `.env` to run more, e.g. `WEB_CONCURRENCY=4`. Each worker paces its NCBI, GEO and PubMed requests on its own, so several workers can exceed the NCBI limit per IP: set `NCBI_API_KEY` with them.

The server listens on port 8000 in the container, and trusts `X-Forwarded-*` headers for a reverse proxy in front of it. Set `ALLOWED_HOSTS` to the public hostname, otherwise the MCP server rejects proxied requests with `Invalid Host header` (DNS rebinding protection of the MCP SDK).

## How tool MCP UIs work

Tool UIs are handled by light-chat, the server only forwards ([`light_chat_ui.mcp_apps`](../packages/python/src/light_chat_ui/mcp_apps.py), from the `mcp-apps` extra of the [Python package](../packages/python/README.md)): raw results of the tools with a UI are sent to the chat in an `mcp-apps` activity, and widgets read their resource and call tools through `/chat` with `forwardedProps.__proxiedMCPRequest`. Tools only visible to apps are hidden from the model. The AG-UI `context` sent by the chat (e.g. a diagram edited by the user) is added to the instructions.

Widgets are in [`mcp_servers/widgets/`](mcp_servers/widgets), declared with their tools in the `*_apps.py` modules of each resource, on the MCP Apps extension of [`mcp_servers/apps_common.py`](mcp_servers/apps_common.py) with the helpers. Each widget is bundled by Vite with its scripts, styles and npm dependencies (MCP Apps SDK, d3, Cytoscape.js...) in one HTML file in `mcp_servers/widgets/dist/` ([`build-widgets.js`](build-widgets.js)), so they load nothing from a CDN. Each widget is one SolidJS component in TypeScript, `<name>.tsx`, with its CSS in the `styles` it exports, built into `dist/<name>.html` with a page generated by the build. The shared modules are in [`lib/`](mcp_servers/widgets/lib): [`mcp-app.tsx`](mcp_servers/widgets/lib/mcp-app.tsx) connects to the host and gives the tool result and host context as signals, [`logos.tsx`](mcp_servers/widgets/lib/logos.tsx) has the logos of the resources and [`common.css`](mcp_servers/widgets/lib/common.css) the styles common to all widgets. They get the full data in the tool `structuredContent`, while the model only gets a summary, and they do not call the APIs themselves. Rows, cells or nodes selected by the user are sent back to the model as context, and buttons send a message about them.

PDN / LAPIS ([`mcp_servers/pdn_apps.py`](mcp_servers/pdn_apps.py)):

- `show_lapis_mutations_over_time`: frequency of mutations and lineages per period, with Wilson 95% intervals as bands and the number of sequences per period
- `show_lapis_country_map`: world map of the sequences by country ([d3](https://d3js.org) and [world-atlas](https://github.com/topojson/world-atlas)), with a ranked list
- `show_lapis_mutation_lollipop`: mutations along the genome or a gene, height by proportion, filterable by minimum proportion

NCBI Pathogen Detection ([`mcp_servers/ncbi/apps.py`](mcp_servers/ncbi/apps.py)) and NDE ([`mcp_servers/nde/apps.py`](mcp_servers/nde/apps.py)):

- `show_pathogen_isolates_table`: isolates with their AMR genes, faceted by country, year, isolation source and genes
- `show_amr_heatmap`: AMR genes by organism group, as share or count of the isolates
- `search_datasets_table`: NDE datasets faceted by repository, pathogen, species, year and technique

GEO ([`mcp_servers/geo_apps.py`](mcp_servers/geo_apps.py)) and BRC Analytics ([`mcp_servers/brc_analytics_apps.py`](mcp_servers/brc_analytics_apps.py)):

- `show_geo_series`: metadata of a series, its samples with their characteristics, and the supplementary files to download
- `show_brc_workflow_matrix`: assemblies of an organism against the BRC Analytics workflows they can run, from the public BRC Analytics MCP server

STRING ([`mcp_servers/string_apps.py`](mcp_servers/string_apps.py)), MyGene ([`mcp_servers/mygene_apps.py`](mcp_servers/mygene_apps.py)) and MyVariant ([`mcp_servers/myvariant_apps.py`](mcp_servers/myvariant_apps.py)):

- `show_string_network`: [Cytoscape.js](https://js.cytoscape.org) network of the proteins, edges colored by their main evidence channel, nodes by cluster
- `show_gene_card`: summary, chromosome position and gene structure, GO terms and orthologs of a gene
- `show_variant_card`: ClinVar significance, gnomAD frequencies by population and prediction scores of a variant
