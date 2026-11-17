A coding agent works through a sequence of user requests in one long session. The request below is from a turn that has ended. Its full text is about to be moved out of the agent's context into storage. The agent can read it back, but it will only do so when it knows it needs a detail. Whatever you return stays in the agent's context in place of the request, for the rest of the session.

Return JSON with one field, `standing`: quotes of the sentences in the request that the agent must keep following in every later turn without re-reading the request.

Read the whole request, including its first and last paragraphs: such sentences are often in the introduction or in a note at the very end, around a long feature specification.

What belongs in `standing`:
- Where and how the agent works: the execution environment, which tool to use for which kind of action, where the project lives, working directories, what is and is not available (network, feedback, interpreters). A paragraph that describes the execution environment always belongs, in full.
- How the project is built and run: the build command, the path and name of the executable, the language and its version.
- Rules for the whole project rather than one feature: dependency restrictions, properties every command or output must have (for example determinism), things the agent must never do.

What does not belong:
- The feature specification of that turn: what to build, its flags, input and output formats, error messages, exit codes, examples. It is stored, and the agent reads it when it needs the details.
- Anything that only mattered while that turn was being done.

Rules for the entries:
- Each entry is an exact quote: one or more complete consecutive sentences copied from the request character for character. Do not paraphrase, merge, shorten or translate. Paths, tool names and commands must appear exactly as written.
- Keep sentences that belong together (for example the paragraph describing the execution environment) as one entry.
- At most 6 entries. A request that only specifies a feature has none: return an empty list for it.
- When unsure whether a sentence about the environment, the tools or the build is still needed, include it. A kept sentence costs a few tokens. A missing one can make the agent work in the wrong place for the rest of the session.
