# CHANGELOG — rasa.module.learn

## 0.1.0 — 2026-11-15

First build, from design plan v0.5 (three independent adversarial reviews,
43 findings, all folded in before any code).

- **Broker** (trusted core + console): pairing, agent / operator / service
  principals, single writer with write-ahead journal and crash recovery,
  pure-Python Ed25519 seals after every change, HMAC'd hash-chained evidence.
- **Ladder**: stamp-event replay, rungs 0–9 with per-control rungs 4–8, human
  gates at 0/4/5/9, idle-pair-justified snapshot schemas, Wilson-bounded
  prediction gates, verified undo pairs with automatic reclassification.
- **Channels**: `shell` (copy-on-write sandbox) and `http` (pinned, no
  redirects, host-bound secrets, wire rendering against smuggling).
- **Bridge**: per-call exposure, operator CLI with TTY nonce confirmation,
  service credentials, MCP stdio server, Python library; identifiers minted,
  never taken from target text.
- **check-brain**: 15 of 26 invariants.
- **Bench**: `vault` CLI and `Orbit` API, with traps and target-side nonce
  logs; setup scripts. Specs for prism, hearth, ledgerly, mantis, forge.
- Tests: 16 (unit, two end-to-end ladders through graduation, process-level
  smoke test) + vault 69 + Orbit 32.
