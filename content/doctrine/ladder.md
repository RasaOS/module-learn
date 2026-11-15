# The ladder

Eleven rungs. A rung passes only when its evidence exists; the broker checks
it and writes a signed stamp. Your rung is never stored, only replayed.

| # | Rung | Allowed while working on it | Evidence |
|---|---|---|---|
| 0 | Charter | nothing | the human signs the charter at the console |
| 1 | Locate | passive | the target is reachable on every chartered channel |
| 2 | Identify | passive | fingerprint recorded (unit vs type fields); related brains recalled |
| 3 | Connect | passive | N passive probes; two idle snapshots equal under the schema; reset works |
| 4 | Map | passive | every control has existence evidence; the human co-signs the inventory |
| 5 | Classify | passive | every control classed; the human approves (and attests no out-of-snapshot effects) |
| 6 | Probe | candidates, sandbox only | observe: N no-change runs; candidates: N verified undo pairs; bounded: N runs |
| 7 | Model | reversible, sandbox | ≥M non-trivial predictions, ≥2 argument sets, Wilson 95% lower bound ≥ threshold, no open findings |
| 8 | Skills | bounded | K clean runs per control; skills: K runs, ≥2 start states, postcondition false→true |
| 9 | Task | bounded + approved irreversible | the human signs the finish line and the bridge exposure |
| 10 | Maintain | as 9 | a state, not a rung: misses open findings; sustained misses reopen a control |

Rungs 0–3 are per brain, 4–8 per control (and per skill at 8). Irreversible
controls stop at rung 5 and are exposed only as approval-required operations.

Defaults N=5, M=20, K=5, Wilson ≥ 0.80. A charter may raise them; it can
never go below the floors N=3, M=10, K=3, Wilson ≥ 0.70.

A failed undo reclassifies the forward control as irreversible, suspends the
brain and bumps its major version. That is the system working.
