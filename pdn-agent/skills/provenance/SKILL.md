---
name: provenance
description: >-
  Write the provenance of answers given earlier in the conversation, as the materials and methods section of a
  scientific paper, with a script to reproduce the results. Use when the user asks for the provenance or the methods
  of an answer, how a result was obtained, where a number comes from, or how to reproduce, verify or cite it.
---

# Provenance of an answer

Write the materials and methods of answers already given in this conversation, for a reader who was not in it: a
reviewer or a colleague who has to check each claim and re-run the work. The tool calls of the previous turns, with
their arguments and results, are the only evidence. Nothing is written from memory.

## 1. Collect the evidence

Read the conversation and list every tool call behind the answers to document: tool name, arguments, result. Keep the
calls that failed, returned nothing or were discarded, they are part of the method.

Do not run the queries again. The provenance documents the retrieval the answer was built on, and a live database can
return something else now. The one exception is a fact the methods need and the conversation lacks, such as the release
or data version of a database, when a tool returns it: call that tool, and say the fact was retrieved afterwards.

If no tool call backs the answer, say that it was not built on retrieved data and that there is nothing to document,
and offer to answer the question again from the data resources.

## 2. Ask the user what you cannot read from the conversation

Ask before writing when the answer changes what you write:

- Which answers to cover, when several results are in the conversation and the request does not point to one. A request
  about "this answer" means the last answer built on tool calls.
- Facts only the user has: what they selected or filtered in an interactive view when it is not in the conversation,
  where a file or a list of identifiers they gave comes from, why they asked for a threshold, a period or an exclusion.
- The script, when the conversation suggests Python does not fit: another language, or an environment without network
  access.

Ask at most three short questions in one message, each with the choice you would make by default, then stop and wait
for the reply. Do not ask what has an obvious default: take it, and state it as an assumption in the text. Do not ask
again what the user already answered, and write directly when they ask you to go ahead.

## 3. Write the methods

Write as in the methods of a paper: past tense, exact values, no evaluation words. This replaces the plain prose
format of the answers: use the headings below, in this order, and leave out a section that has nothing to report. If
the tool results contradict something stated in the documented answer, start with a `Correction` paragraph saying what
was wrong and what the data shows.

### Data sources

A table with one row per resource: the resource, what it was used for, how it was accessed (tool and API endpoint), its
version or release, and the date of access. Give a version only when a tool result reported it, `not reported`
otherwise. For the date use the timestamps of the tool results when they have one, otherwise the current date given in
your instructions, saying it is the date this provenance was written.

Then one sentence on the agent: the queries were written by a language model and run through MCP tools. Name the model
given in your instructions, as the one that wrote this provenance.

### Data retrieval

The calls as numbered steps, in the order they ran, calls made together grouped in one step. For each step:

- why this resource and this query, in one sentence, and why it was preferred where another resource could have
  answered
- the tool name and its exact arguments, in a `json` code block
- the query as the API received it when the result reports it (the translated query, the full SPARQL query), and the
  API URLs reported by the result of this call, all of them, copied verbatim. Never the URL of another call
- what came back: the counts, identifiers or records carried to the next steps
- for a failed or empty call: the error or the empty result, and what was changed in the next attempt

### Data processing

How each number of the answer was derived from the retrieved records: filters, deduplication, the denominator of each
proportion, the field that was counted, rounding. Say which operations were done by a tool and which by the language
model reading the results (sums, rankings, a selection among the records), the second kind is not reproduced by calling
the API again and has to be checked with the script. Include what the user selected in an interactive view.

### Results and supporting evidence

A table with one row per claim of the answer: the claim, its value, the retrieval step it comes from, and the field or
record of the result that supports it. A claim that no call supports gets a row saying `not supported by the retrieved
data`: do not leave it out.

### Limitations

What the data cannot establish, and the caveats reported by the tools: truncated results, coverage and its
denominator, records dropped by the API, notes on how to read a count. Say when literature was used as context only,
and that the queries were generated by a language model.

### Code availability

A script is relevant when at least one claim of Results and supporting evidence comes from a tool result. It runs the
same tools with the same arguments on the MCP servers listed in your instructions, so it gets results with the
structure of the ones in this conversation, and computes the numbers of the answer again from them:

- Python with the MCP SDK declared as inline dependency, run with `uv run script.py`, unless the user asked for
  something else
- a header comment with the question, the date, and what the script reproduces
- one function per retrieval step supporting a row of Results and supporting evidence, named after its number in Data
  retrieval, with the exact arguments of the call. Its docstring has the API URLs reported by the result of that
  call, copied verbatim, which are the requests to check without the MCP server. Leave out the calls that failed or
  were replaced by a corrected one
- complete arguments: no `...` and no shortened list. A long list that follows a pattern can be built with code, when
  it gives exactly the values that were sent
- values read from the results with the field names seen in the tool results of this conversation, never a field
  you have not seen
- every number of the answer computed from the results of the script, with the operations of Data processing. The
  values reported in the answer are only written as the `reported` argument of `check`
- each value printed next to the reported one, without stopping when they differ: the databases are live, a
  difference is information
- no credentials in the script

Start from this skeleton, with the URLs of the MCP servers of your instructions in `SERVERS`:

```python
# /// script
# requires-python = ">=3.11"
# dependencies = ["mcp>=2"]
# ///
"""Reproduces: <question>

Written on <date> from the tool calls of the Pathogen Data Network agent. Run with: uv run script.py
The databases are live: the values can differ from the ones reported on that date.
"""

import asyncio
import json

from mcp import Client

# MCP servers of the tools
SERVERS = ["<URL of a MCP server>"]


async def call_tool(name: str, args: dict):
    """Result of a tool, called on the first server that has it. Parsed when it is JSON"""
    for url in SERVERS:
        async with Client(url) as client:
            if name not in [t.name for t in (await client.list_tools()).tools]:
                continue
            result = await client.call_tool(name, args)
            text = "".join(c.text for c in result.content if c.type == "text")
            if result.is_error:
                raise RuntimeError(f"{name} failed: {text}")
            try:
                return json.loads(text)
            except ValueError:
                return text
    raise RuntimeError(f"No server has the tool {name}")


def check(label: str, reported, value) -> None:
    """Value computed now, next to the one reported in the answer"""
    print(f"{label}: reported {reported} · now {value} · {'same' if reported == value else 'DIFFERENT'}")


async def step_1():
    """Step 1 of Data retrieval: <what it retrieves>

    API request: <URL reported by the tool>
    """
    return await call_tool("<tool name>", {"<argument>": "<value>"})


async def main() -> None:
    result = await step_1()
    check("<claim>", <reported value>, result["<field>"])


asyncio.run(main())
```

You cannot run code: say under the script that it was written from the recorded calls and has not been executed, and
never show an output for it.

When no script is relevant (no claim comes from a tool result, or the answer only displayed an interactive view), say
so in one sentence.

### Sources

A list of the databases with the exact URLs of the tool results, copied verbatim. Papers only when they were fetched
with a tool, marked as context.

## Rules

- Every value, identifier and URL traces to a tool result of this conversation. Write `not reported` for what is
  missing, never fill a gap from memory, and never shorten, rebuild or guess a URL.
- Report the calls as they happened, dead ends included. Do not tidy the method into the one that should have been
  used.
- Complete before short: a reader must be able to re-run every step. No padding beyond that.
