"""JSON description of the tools of MCP servers: their MCP definition, typed with EDAM terms.

The EDAM terms of the tools are in the reference file `annotations.json`, kept in git to be reviewed and edited. It is
filled by `annotate.py`: a model picks the topics of a tool, the formats it returns and the data types of its inputs
and outputs among the EDAM terms listed in its prompt. Terms not in this list are dropped, and the labels are the ones
of EDAM. The description of a tool is its MCP definition with these terms and the URL of its server.
"""

import asyncio
import csv
import json
import re
from pathlib import Path
from typing import Any

import httpx2 as httpx
from mcp_types import Tool
from pydantic import BaseModel, Field, TypeAdapter
from pydantic_ai import Agent
from pydantic_ai.models import Model

EDAM_URL = "https://edamontology.org/EDAM.tsv"
# Branches of EDAM listed to the model, the prefix of their identifiers, e.g. `data_2044`
EDAM_BRANCHES = ("topic", "data", "format")


class Term(BaseModel):
    """Term of EDAM"""

    id: str = Field(description="Identifier of the term in the lists with the `edam:` prefix, e.g. `edam:data_2044`")
    label: str = Field(description="Label of the term in the lists")


class ParamAnnotation(BaseModel):
    """Data type of an argument of the tool, or of a field it returns"""

    name: str = Field(
        description="Name of the argument in the input schema, or path of the field in the result with dots between "
        "the levels and `*` for keys that vary, e.g. `results.run_accession` or `matches.*.symbol`"
    )
    data: Term = Field(description="EDAM data term of its values")


class Annotation(BaseModel):
    """Semantic description of a tool"""

    description: str = Field(
        "", description="2 to 4 sentences: the resource queried, the data returned, and what it is used for"
    )
    keywords: list[str] = Field([], description="5 to 10 search keywords: resource, entities, organisms, methods")
    topics: list[Term] = Field(
        [],
        description="EDAM topic terms of the kinds of entities described by the data returned by the tool, and of "
        "its scientific domain. All the terms that apply",
    )
    formats: list[Term] = Field(
        [], description="EDAM format terms of content returned inside the JSON result, e.g. FASTA. Not JSON itself"
    )
    inputs: list[ParamAnnotation] = Field([], description="Arguments of the tool with a matching EDAM data term")
    outputs: list[ParamAnnotation] = Field(
        [],
        description="Fields returned with a matching EDAM data term: from the output schema when there is one, "
        "otherwise only the fields whose name is given in the description of the tool. Empty when it does not "
        "give field names",
    )


# Annotations of the tools by server ID and tool name, the content of the reference file
Annotations = dict[str, dict[str, Annotation]]


def load_annotations(file: Path) -> Annotations:
    """Annotations of the reference file, none when it does not exist"""
    return TypeAdapter(Annotations).validate_json(file.read_bytes()) if file.exists() else {}


def dump_annotations(annotations: Annotations) -> str:
    """JSON of the reference file: tools sorted by name in each server, with one line per keyword list, term,
    argument and field, so it is short to review and edit by hand"""

    def value(v: Any) -> str:
        if isinstance(v, list) and v and isinstance(v[0], dict):
            items = ",\n".join(f"        {json.dumps(i, ensure_ascii=False)}" for i in v)
            return f"[\n{items}\n      ]"
        return json.dumps(v, ensure_ascii=False)

    servers = []
    for server, tools in annotations.items():
        blocks = []
        for name in sorted(tools):
            fields = ",\n".join(f"      {json.dumps(k)}: {value(v)}" for k, v in tools[name].model_dump().items())
            blocks.append(f"    {json.dumps(name)}: {{\n{fields}\n    }}")
        servers.append(f"  {json.dumps(server)}: {{\n" + ",\n".join(blocks) + "\n  }")
    return "{\n" + ",\n".join(servers) + "\n}\n"


def read_edam(file: Path) -> dict[str, str]:
    """Labels of the EDAM terms by identifier, e.g. `data_2044`, without the obsolete ones"""
    with file.open(encoding="utf-8", newline="") as f:
        rows = csv.DictReader(f, delimiter="\t")
        terms = {r["Class ID"].rsplit("/", 1)[-1]: r["Preferred Label"] for r in rows if r["Obsolete"] != "TRUE"}
    return {id: label for id, label in terms.items() if id.split("_")[0] in EDAM_BRANCHES}


async def load_edam(file: Path) -> dict[str, str]:
    """EDAM terms from the file, downloaded from edamontology.org the first time"""
    if not file.exists():
        async with httpx.AsyncClient(follow_redirects=True, timeout=60) as client:
            response = (await client.get(EDAM_URL)).raise_for_status()
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(response.content)
    return await asyncio.to_thread(read_edam, file)


def annotation_prompt(edam: dict[str, str]) -> str:
    """Instructions of the model annotating a tool, with the ontology terms it picks from"""
    branches = "\n\n".join(
        f"# EDAM {branch} terms\n\n"
        + "\n".join(f"{id} {label}" for id, label in edam.items() if id.startswith(f"{branch}_"))
        for branch in EDAM_BRANCHES
    )
    return (
        "You describe a tool of an MCP server giving access to biological data, so it can be found and its inputs "
        "and outputs understood. Describe the data it takes and returns with the EDAM terms listed below.\n"
        "Only use terms from these lists, with their identifier and label copied exactly. Pick the most specific "
        "term that is certainly right, and leave a term out when none fits: no term is better than a wrong one.\n"
        "Only describe what the name, description and schemas of the tool state, do not guess fields or behaviors, "
        "and never make up the name of a returned field.\n"
        "Topics: every topic term that applies, without a limit on their number. First the kinds of entities "
        "described by the data returned (e.g. `Proteins`, `Gene transcripts`, `Small molecules`, `Genetic variation`, "
        "`Molecular interactions, pathways and networks`), one term for each kind, then the scientific domain of "
        "the data. No broad term such as `Biology`, `Medicine` or `Bioinformatics` when a narrower one applies. "
        "Do not use `Biological databases` unless the tool is about a database itself.\n"
        "Data terms: the most specific identifier or name term (e.g. `NCBI taxonomy ID`, `Gene symbol`, `UniProt "
        "accession`), `Accession` or `Identifier` when EDAM has none. `Keyword` for a search text, `Query script` "
        "for a query in a query language, `Text` for a question in natural language. No term for counts, dates, "
        "flags, page sizes and other plain values.\n\n" + branches
    )


def tool_prompt(server: str, tool: Tool) -> str:
    """Definition of a tool given to the model"""
    schemas = f"Input schema:\n{json.dumps(tool.input_schema)}"
    if tool.output_schema:
        schemas += f"\n\nOutput schema:\n{json.dumps(tool.output_schema)}"
    return (
        f"MCP server: {server}\nTool: {tool.name}\nTitle: {tool.title or ''}\n\n{tool.description or ''}\n\n{schemas}"
    )


def ground(annotation: Annotation, edam: dict[str, str]) -> Annotation:
    """Drop the terms that are not in EDAM, and set the `edam:` prefixed identifier and the label of the others
    from EDAM"""

    def edam_term(term: Term | None, branch: str) -> Term | None:
        if term is None:
            return None
        # Identifier in the lists, models also write it without the prefix or as the full IRI
        id = re.split(r"[:/]", term.id)[-1]
        if id not in edam or not id.startswith(f"{branch}_"):
            # Wrong number with the right label: the term with this label
            id = next((i for i, label in edam.items() if label == term.label and i.startswith(f"{branch}_")), None)
        return Term(id=f"edam:{id}", label=edam[id]) if id else None

    def edam_terms(terms: list[Term], branch: str) -> list[Term]:
        grounded = [t for term in terms if (t := edam_term(term, branch))]
        # Without the duplicates, in the same order
        return list({t.id: t for t in grounded}.values())

    def edam_params(params: list[ParamAnnotation]) -> list[ParamAnnotation]:
        return [ParamAnnotation(name=p.name, data=t) for p in params if (t := edam_term(p.data, "data"))]

    return annotation.model_copy(
        update={
            "topics": edam_terms(annotation.topics, "topic"),
            "formats": edam_terms(annotation.formats, "format"),
            "inputs": edam_params(annotation.inputs),
            "outputs": edam_params(annotation.outputs),
        }
    )


class Annotator:
    """Model annotating tools with EDAM terms"""

    def __init__(self, model: Model, edam: dict[str, str]):
        self.edam = edam
        self.agent = Agent(model, output_type=Annotation, instructions=annotation_prompt(edam), retries=2)

    async def annotate(self, server: str, tool: Tool) -> Annotation:
        result = await self.agent.run(tool_prompt(server, tool))
        return ground(result.output, self.edam)


def describe_tool(server_url: str, tool: Tool, annotation: Annotation | None = None) -> dict[str, Any]:
    """Description of a tool of the MCP server at this URL: its MCP definition, with the EDAM terms of its
    annotation if it has one"""
    annotation = annotation or Annotation()
    definition = tool.model_dump(mode="json", by_alias=True, exclude_none=True)
    doc = {
        **{k: definition.pop(k) for k in ("name", "title", "description") if k in definition},
        "serverUrl": server_url,
        # Terms as in the reference file. Only the arguments and fields with a term, the others are in the schemas
        **annotation.model_dump(include={"topics", "formats", "inputs", "outputs"}),
        # Rest of the MCP definition: schemas, hints
        **definition,
    }
    return {k: v for k, v in doc.items() if v != []}
