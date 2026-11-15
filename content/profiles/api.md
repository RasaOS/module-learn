# Profile: api (http channel) — built (P2a-core)

What to learn about an HTTP API, and how, without ever surprising it:

1. **Discover passively.** GET only charter-listed paths: the docs/spec you
   were given, well-known spec locations the charter opts into. Links the API
   offers (`_links`, `Link`, `next`, `Location`) are *existence evidence*;
   never fetch one that is not charter-listed. Mark doc reads with `--doc`.
2. **Auth.** Read the scheme from 401 `WWW-Authenticate`, the spec's
   `securitySchemes` and error text. The human binds the credential at the
   console (`secret set NAME host`); you reference NAME in the charter
   (`auth.kind`: bearer | header | client_credentials). Learn token lifetime,
   refresh, and which scopes each operation needs (403 insufficient_scope).
3. **Account identity.** Point `whoami` at an account endpoint so the brain
   fingerprints *the account* (id + live/test marker), not just the host. A
   different account later means the guard refuses.
4. **State probes** for snapshots: list/read endpoints, paginated
   (`items_field`, `cursor_param`, `cursor_field`). Snapshots fail on error
   responses instead of recording them.
5. **Map operations** as `(method, path template)` with typed params; query
   and body keys are limited to what you declare. The HTTP method is only a
   prior: a GET can bill, a DELETE can be soft.
6. **Probe in the sandbox account** (`env: sandbox` + a reset): create→delete
   pairs, required fields by omitting one at a time, enums and constraints
   from 400/422 bodies.
7. **Model**: response schemas, pagination style, rate limits, async (202 +
   polling), idempotency keys, the links between operations (a field from one
   is an input to another). Record them as facts with the api relations.

Docs are hypotheses. When the server disagrees with its OpenAPI document,
the server wins and the disagreement is a finding.
