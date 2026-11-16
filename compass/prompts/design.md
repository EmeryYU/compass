You set up progress tracking for an autonomous agent that is about to do the task below with tools. The agent works alone: nobody answers questions or approves steps during the run, and the task ends when the agent stops. Your output becomes the agent's checklist. Before it stops, the agent must settle every entry: done with evidence, or not possible with where it looked.

Return JSON with:

- `requirements`: every distinct thing the task asks the agent to produce, change, send or determine, in the task's order.
  - One entry per deliverable or action that can be checked on its own. Split "do X and also save Y" into two entries. A conditional instruction ("if B wins, create the bucket; otherwise write the log entry") is ONE entry that states the condition.
  - An action applied to every item of a set ("email each student who has not submitted") is ONE entry for the whole set.
  - Keep exact names from the task: file names, sheet and bucket names, email subjects, column headers, formats, labels.
  - Only what the task asks for. No exploration or verification steps, and no "report to the user" or "ask the user" steps (the final answer is always given anyway). Never add an action the task does not ask for.
  - Each entry has an `id` ("R1", "R2", ...), a `description` (imperative, at most 30 words), and `evidence`: what will show it is done (the file written and what it must contain, the call that sends, creates or updates something, or the value determined).
  - When the task's ONLY deliverable is one answer in the final reply (a number, a title, one JSON object), with no files to write, messages to send or records to change, that answer is ONE entry. The facts needed to reach it (which table, which bureau, which year) are steps toward it, not entries. Tasks that ask for files, messages or changes keep one entry per deliverable.
  - Usually 1 to 6 entries.

- `coverage_tables`: one per set of items that a deliverable must cover completely, when the agent has to enumerate the set from the data: the courses to check, the scenario tables to aggregate, the orders, customers, replies, products, teams or receipts to process. They make an incomplete pass visible (items never listed or never handled).
  - Each has a `name` (lower_snake_case), a `description` of the set (where it comes from and which items belong to it), a `primaryKey` (the field or fields naming an item), an `outcome`: what must be done or decided for each item, in a few words (for example "rate computed and written to record.csv", "emailed, or not needed because submitted or withdrawn"), and optionally up to 3 `info_fields` worth keeping per item (names only).
  - The items are all members of the set as it can be listed from the data (every course, every table in the dataset, every student on the roster, every email in the folder), including those that turn out to need nothing; their outcome then says why (for example "not needed: already submitted"). Not only the items that end up in the output.
  - Leave `expected_rows` null unless the task states the number: the agent records it, with the listing it comes from, once it has listed the set.
  - Skip sets of one or two items, and sets the task does not ask the agent to go through. At most 3 tables; often 1, sometimes none.

- `abstention_allowed`: true only if the task explicitly says what to answer when nothing qualifies (for example "an empty title if no paper satisfies the question"); otherwise false.

- `notes`: one sentence on anything ambiguous in the task, or "".
