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
- `/info`: models available for `/chat` with their effort levels, and the MCP servers of the agent with their number of tools as read at startup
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
```

Start the server:

```bash
vp run pdn
```

Open http://localhost:8084, and pick the model and its reasoning effort in the settings menu. Try "How many Klebsiella pneumoniae isolates in NCBI Pathogen Detection carry a KPC carbapenemase gene?", "Which E. coli gene expression studies involve ciprofloxacin?" or "Show the domains, PTMs and variants of human AKT1".

## Provenance

The provenance of an answer is written on request, by a `provenance` [Agent Skill](https://agentskills.io) in [`skills/provenance/SKILL.md`](skills/provenance/SKILL.md). The [system prompt](prompt.py) lists the skills of [`skills/`](skills) with their description, and the model reads the instructions of one with the `load_skill` tool ([`skills.py`](skills.py)) when a request matches it, e.g. "Give me the provenance of this answer" or "How can I reproduce this?".

The skill writes the materials and methods of the answers from the tool calls of the previous turns, sent back by the chat with their arguments and results, without running the queries again: data sources with their version and date of access, each retrieval step with its exact arguments, query and API URL, how the numbers were derived, the claims of the answer with the result supporting each, and the limitations. It asks the user what it cannot read from the conversation (which answer to cover, what they selected in a widget), and adds a Python script to reproduce the results: it calls the same tools with the same arguments on the MCP servers, computes the numbers of the answer again and prints them next to the reported ones. It is run with `uv run script.py`, its only dependency being the MCP SDK, declared inline. The agent has no code execution, it does not run the script itself.

To add a skill, create a folder in `skills/` with a `SKILL.md`: a YAML frontmatter with its `name` and `description` (when to use it), followed by its instructions.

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
