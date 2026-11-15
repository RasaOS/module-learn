# .claude/learn — the installed learner (`rasa.module.learn`)

| Path | What it is | Who uses it |
|---|---|---|
| `bin/learn-broker` | the trusted broker + its console | **you**, in your own terminal |
| `bin/learn` | the client (requests only) | Claude, via the `/learn` skill |
| `bin/check-brain` | offline verifier | anyone |
| `bin/rasa-bridge` | call graduated operations (operator / service) | you, scripts, cron |
| `bin/rasa-bridge-mcp` | the same, as an MCP server | any AI agent |
| `lib/rasalearn/` | the runtime (Python 3 stdlib only) | — |
| `doctrine/`, `profiles/` | how learning works, per medium | Claude |
| `templates/` | charter and skill skeletons | Claude |
| `settings/claude-tier-s.example.json` | Claude Code settings that wall the model off | you (merge by hand) |
| `drafts/` | the only place Claude writes | Claude |
| `run/` | socket address + the agent credential (git-ignored) | — |
| `INDEX.md` | generated list of brains | everyone |
| `broker.pub` | the broker's public key (verifies every brain) | check-brain |

## Start

```
.claude/learn/bin/learn-broker           # keep this terminal open: it is the console
```

At the console: `pair` → gives a code; Claude runs `learn pair <code>`.
`queue` / `show <id>` / `approve <id> <nonce>` handle everything waiting for you.
`secret set NAME host` stores a credential (hidden input) bound to one host.
`halt` stops every act immediately.

The broker's private state (keys, secrets, sandboxes) lives in
`~/.local/state/rasa-learn/` (override with `RASA_LEARN_STATE` or `--state`).
Claude must not be able to read it: merge the example settings into your
**user** Claude Code settings. For hardware or real accounts, run the broker as
a separate OS user (separation tier H).
