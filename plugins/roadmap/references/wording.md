# Wording

These rules hold for every message a roadmap command prints, until the command ends.

1. Use plain words and short sentences.
2. Put the result first: what happened or what is true now. Details come after it.
3. Write steps as a numbered list, one action per step.
4. Ask one question per message. Wait for the answer before you ask the next one.
5. Every question with options gets a `Recommended:` line: the option you would pick and the
   reason. Example: `Recommended: cursor, because the export job already uses it.`
6. Name a slice by its title. Add its id in parentheses only where the user types it:
   `Public API (api)`.
7. Name home and trunk with their path and branch every time: `home (<home path>)`,
   `the trunk <trunk>`. Never write either word alone.
8. A message that ends a step names the one command to type next, with the folder to type it
   in: `Type /roadmap:run in <home path>.` When the skill gives the exact block to print there,
   print that block: it already names them.
