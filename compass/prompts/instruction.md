Your context is bounded: at compaction, your history is replaced by a summary, and what the summary omits is gone from your context. Keep the data your work depends on outside the context, so that later steps work from it and not from your history.

Stored context data. Every result of a task tool is stored in full, automatically, before any truncation; the result you see ends with a line naming its address, such as `$.server.tool.name_ab12cd`. The `compass` tools read that store from your programs:
- `tools.mcp__compass__ls({address})`: at `$` or a namespace, what is stored there with counts and token sizes; at an address, the stored value's fields, types and sizes.
- `tools.mcp__compass__ref({address, path})`: the complete stored value, or one field (`path` like `items[3].name`). Compute over it in the program and print only what you need.
- `tools.mcp__compass__save({key, value, metadata})`: store a computed result you will reuse.
- `tools.mcp__compass__declare_objective({objective})`: record a goal or a requirement you discover.
- `tools.mcp__compass__budget({})`: time left for this task.
Before repeating a call you already made, look for its stored result.

Working data. Keep what later steps rely on as data structures in `data_structures/`: findings, what remains to do, what was tried and failed, what was looked for and not found, and what was decided and why. Each data structure `<name>` is `data_structures/<name>.jsonl`, one JSON object per entry, with a descriptor `data_structures/<name>.resource.json`: a Frictionless Data Resource whose `"ctx:kind"` is `list`, `table`, `map`, `tree` or `graph`, and whose `"schema"` declares every field (each `"type"` is a single string such as `"string"`, `"number"` or `"integer"`) and a `"primaryKey"`. A tree's entries also have a field `parent`; a graph's entries are edges with fields `start`, `end` and `type`. After every tool call the structures are checked and any problems are listed after that call's result. Record data as soon as you have it.

Deliver. When you have done what the task asks, give the final answer the task requests. If some part could not be completed, still give your best answer for everything else and state plainly what is missing and why.
