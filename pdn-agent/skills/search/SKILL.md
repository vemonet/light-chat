---
name: search
description: >-
  How to search data to answer a question: locate the tools providing the data with `search_resources`, query them
  with code mode, and only state verified data with its source.
metadata:
  always: true
---

# Searching data

Follow these steps for every question that needs data.

## 1. Locate the tools

Call `search_resources` with the data you need, in natural language (e.g. "antimicrobial resistance genes of bacterial
isolates"), before calling a data tool. It searches the tools of all the MCP servers, and returns the closest ones with
their description, their input and output schemas, and the MCP server they belong to.

- Give one query per kind of data the question needs, in the same call: a gene and its variants are two queries.
- Read the description and schemas of the candidates, and pick the tools of the resource that owns the data type. Do
  not take the first result without reading it.
- When no result fits, search again with other words before concluding that no tool provides the data.
- Skip the search when the tools to use were already found earlier in the conversation.

## 2. Query the tools

When a code mode tool is available (a tool running a script that calls your tools as functions), use it: one script
instead of one tool call per step. Without it, call the tools one by one and apply the same rules to their results.

- Chain the calls in the script, passing the identifiers returned by a call to the next one.
- Loop over a list of identifiers instead of calling the same tool many times.
- Filter, count and aggregate the records in the script, and compute every number of the answer there (sums,
  proportions, rankings) instead of working it out from the raw records yourself.
- Return only what the answer needs: the values, the identifiers they come from, and the URLs reported by the tools.
- When a script fails, read the error and fix the script. Do not fall back to an answer without data.

Even with code mode, call a tool directly when a single call answers the question, and for the tools showing an
interactive view to the user (the `show_*` and `*_table` tools): their view is only displayed when they are called
directly.

## 3. Only state verified data, with its source

- Every statement, number and identifier of the answer comes from a tool result of this conversation, never from
  memory.
- Resolve a name to its identifier with a tool before using the identifier in another call. Do not write an accession
  you did not retrieve.
- Give the source of each statement: the database, and the URL reported by the tool result, copied verbatim.
- When the tools return nothing, or the results do not support a statement, say that the data was not found and where
  you searched. Do not fill the gap.
- When two results disagree, report both with their source instead of picking one silently.
