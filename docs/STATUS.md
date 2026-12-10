# Status — what 0.1.0 builds, and what it doesn't yet

Design: [`PLAN.md`](PLAN.md) v0.5 (with three independent hardening reviews
folded in) and [`TEST_PLAN.md`](TEST_PLAN.md) v0.5. This page is the honest
map from that design to this code.

## Built and tested

| Area | What works | Tests |
|---|---|---|
| Broker core (P1) | human console (pair, approve with nonce, answer, deny, secrets, services, halt, reconcile); agent / operator / service principals; single writer; write-ahead journal + crash recovery; Ed25519 seal of every brain after every change (pure Python, RFC 8032 vector-checked); HMAC on every chain record; guard fails closed on any hand edit | unit + e2e |
| Ladder (P1) | stamp-event replay; rungs 0–3 per brain, 4–8 per control and skill, 9 graduation; human gates 0, 4, 5, 9; floors N=3 M=10 K=3 Wilson 0.70 | e2e (vault, Orbit) |
| Evidence (P1) | hash-chained records; structured facts with recomputed source rank; snapshot schema whose ignore/tolerance entries need idle-pair evidence; predictions with null-baseline rule and Wilson bound; undo verification with automatic reclassification + suspension + major bump on failure | unit + e2e |
| Guard (P1) | passive-only before rung 6; sandbox-only at rungs 6–7; unclassified = irreversible; single-use, argument-bound approval tokens; agent ceilings; service scopes; typed bounds (range, enum, path_under, path_not_under, pooled rate); live unit-fingerprint check; act budgets | unit + e2e |
| shell channel (P1) | copy-on-write sandbox + reset from seed; charter-listed passive probes; argv rendering (no shell); scrubbed env + nonce; channel-level file-tree snapshots; bwrap / sandbox-exec isolation when present | e2e + CLI smoke |
| http channel (P2a-core) | address pinning, private addresses only with `allow_private`; no redirects; passive GET on listed paths only; bearer / header / client-credentials auth from the broker's host-bound secret store; secret scrubbing; wire rendering with percent-encoded path params and declared query/body keys (B-03); read-only 429 retries; paginated state probes; account fingerprint via whoami; error bodies never recorded as state | e2e (Orbit) |
| Agent output (B-13) | personal data tokenized for agents (`pii_…` placeholders, de-tokenized only inside acts) | e2e (Orbit) |
| Skills (P1) | AST lint (import allowlist, forbidden names, literal declared controls); declarative postconditions; run in a subprocess sandbox speaking JSON lines; digest-pinned | e2e |
| Bridge (P2a-core) | gateway with per-call exposure from the replay; operator CLI with TTY nonce confirmation for irreversible ops; service credentials; MCP stdio server; Python library; minted identifiers (B-02); data manifest, no per-brain code | e2e |
| Generated context | INDEX.md and per-brain SKILL.md from enumerated fields only | e2e |
| check-brain | I-01…I-07, I-09, I-10, I-12, I-13, I-15, I-16, I-19, I-21, I-25, I-26 | e2e |
| Install | `bin/init` from `rasa.module.core`, manifest-driven; `bin/check-manifest` | CLI smoke |
| Bench | `vault` (69 tests), `Orbit` (32 tests), setup scripts | own suites |

## Not built yet (planned, by phase)

| Phase | Missing |
|---|---|
| P1 hardening | the broker **core/worker split** (B-08): HTTP/JSON parsing still runs in the broker process; skill sandbox profiles are untested on macOS; host-global fenced leases across brokers (today: one broker per project, serialized) |
| P2a-core | `media` profile (D11: ffmpeg-first; **unreleased progress:** the instrument layer `rasalearn.media` has a pure-stdlib WAV reader/writer and an EBU R128 meter, not yet wired into snapshots) and the Prism bench; GraphQL / JSON-RPC handling; standing approvals; `deps.lock`; best-effort commits per stamp |
| P2a-late | `monitor` profile (watches, alerts, automations), AI wake launcher, local-HTTP front door, webhook receiver, export, Hearth bench |
| P2b | `browser` channel, Ledgerly bench |
| P3 | `serial` channel + simulator, class extraction and inheritance, composites, maintain windows, Mantis and Forge benches |
| P4 | tier H automation (separate OS user), `camera` channel, hardware e-stop flow |
| P5 | v1.0 redesigned from real brains; canon SA locks |
| check-brain | I-08, I-11, I-14, I-17, I-18, I-20, I-22, I-23, I-24 |

## Known limitations

- Ed25519 here is not constant-time (fine for the threat model in PLAN §2; it
  is not a general-purpose crypto library).
- Personal-data detection for tokenization is regex-based (emails, card
  numbers, phone numbers).
- Without bwrap / sandbox-exec, shell targets run without network isolation
  (results say `isolation: none`) and skills don't run unless the broker is
  started with `--dev-unsandboxed-skills`.
- Each act-result stores the full before/after snapshot: fine for bench-sized
  targets, heavy for large ones.
- Brain names use `rasa.domain.learned.<id>`; customer publisher prefixes wait
  for the canon task (SA-0XX, G2).
