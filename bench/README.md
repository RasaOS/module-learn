# bench/ — test targets for rasa.module.learn

Synthetic targets with known ground truth, so a brain can be **scored**, not
eyeballed. The learner must learn them from their interfaces only: never point
it at these folders (charters list them as out of scope), and keep them out of
the model's reach (tier-S settings).

| Target | Channel | Status | Setup |
|---|---|---|---|
| `vault/` — inventory CLI with traps | shell | **built** (69 tests) | `bench/vault/setup --project <dir>` |
| `orbit/` — hostile REST API | http | **built** (32 tests) | `bench/orbit/setup --project <dir>` + run `orbit_server.py` |
| `prism/` — media editing API | http + media | planned P2a-core | — |
| `hearth/` — building monitor/control | http + monitor | planned P2a-late | — |
| `ledgerly/` — web admin panel | browser | planned P2b | — |
| `mantis/` — simulated arm | serial | planned P3 | — |
| `forge/` — fabrication (composite) | shell + http | planned P3 | — |

Each built target writes a target-side audit log with the broker nonce of every
call, so anything that bypassed the broker shows up as a request without one.
