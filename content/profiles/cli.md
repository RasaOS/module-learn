# Profile: cli (shell channel) — built

- Passive probes before rung 5: the charter's list (default `--help`,
  `--version`, `help`, `help <word>`). Running any other subcommand is an act.
- Targets run in a copy-on-write sandbox directory (`reset()` restores it from
  the charter's `seed_dir`); `production_dir` is the real working copy.
- Snapshots walk the sandbox: JSON files are flattened into fields
  (`json:<file>#a.b.c`), other files hash into `file:<path>`.
- argv templates: literal strings plus whole-element `{param}` placeholders.
  There is never a shell.
- Every invocation gets `RASA_LEARN_NONCE` in its environment.
