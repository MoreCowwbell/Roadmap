# Security

## Reporting a vulnerability

Report it privately: open the Security tab of this repository and choose "Report a vulnerability".
Do not open a public issue for it. A fix comes in the next release. Only the latest release is
supported, so check that the problem is still there in it.

## What roadmap trusts

Roadmap runs agents on your machine, and it trusts these:

- The repository it runs in. Under `bypassPermissions`, the agents a run starts run commands on
  your machine without asking. Run roadmap only in a repository whose content you trust.
- The roadmap's state file under `docs/roadmap/`, and the setup commands it holds: the run executes
  them as written.
- A `contract.md`: its checks are commands the contract tool runs.
- When Codex is on, the text sent to it: each reviewed slice's spec and plan, a contract's text
  when a slice runs under one, and any file of the repository Codex reads go to OpenAI through your
  own Codex setup.
- The board. It listens on 127.0.0.1 only, serves read-only pages and has no password, so another
  user of the same machine can read it.

## What to send

- What you found, and what someone gains from it.
- The steps to reproduce it, with the smallest repository or state file that shows it.
- The commit or release you tested, your operating system and your Claude Code version.
- Whether it is already public.
