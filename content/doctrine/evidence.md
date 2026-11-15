# Evidence

**No fact without an observation.** The broker records every probe, snapshot,
prediction, act and human answer in a hash-chained log; facts cite record ids.

| Rank | Source | Becomes |
|---|---|---|
| 1 measured | act-result, snapshot, skill-run | confirmed |
| 2 human | a signed console answer | confirmed |
| 3 doc | an observe marked `--doc` (help text, OpenAPI, man pages) | hypothesis |
| 4 inferred | your reasoning, chat | hypothesis |

Measured beats documented. When they disagree, record a fact from the
measurement and say the doc is wrong; that finding is valuable.

Facts are structured: `{subject, relation, value, cites}` with relation one of
effect-sign, magnitude, range, precondition, latency, identity, undo,
schema-request, schema-response, auth, pagination, rate-limit, idempotency,
caching, error-shape, async, link, version.

Snapshots are channel-level state, never the output of a target command with
unknown side effects. A field may be declared volatile (`ignore`) or noisy
(`numeric ± tol`) only with ≥2 idle snapshot pairs showing it vary on its own.
A field that changes only when you act is not volatile: it is an effect.
