# rasa.module.learn

**Tell it what to learn. It learns to operate it, then hands you the controls.**

`rasa.module.learn` is a RasaOS `module` that teaches itself to operate a target
(today: command-line tools and HTTP APIs) by climbing an **evidence-gated
ladder**. Each thing it learns becomes its own **brain**, a `domain` Element
(shape `learned`) under `<project>/elements/`. Every brain that graduates is
exposed through the **bridge**: deterministic access for you, any AI agent,
scripts and cron, with no AI in the request loop and the same guard on every call.

**Authority never sits with the model.** A **broker** you start in your own
terminal owns the targets, writes and signs every brain, runs model-written code
in a sandbox, and asks you, at its console, to approve every risky step.

- Play with it: [`docs/QUICKSTART.md`](docs/QUICKSTART.md)
- What's built vs planned: [`docs/STATUS.md`](docs/STATUS.md)
- Design (hardened by three independent reviews): [`docs/PLAN.md`](docs/PLAN.md), [`docs/TEST_PLAN.md`](docs/TEST_PLAN.md)

## The ladder

| # | Rung | Gate |
|---|---|---|
| 0 | Charter | you sign what to learn, the finish line, limits |
| 1–3 | Locate · Identify · Connect | passive probes only; stable snapshots; reset works |
| 4 | Map | every control found with evidence; you co-sign |
| 5 | Classify | every control gets a risk class; you approve |
| 6 | Probe | sandbox only; every undo proven |
| 7 | Model | predicts effects before acting, statistically |
| 8 | Skills | repeatable workflows |
| 9 | Task | you sign the finish line and what the bridge exposes |

## Layout

```
rasa.json  VERSION  README.md  CLAUDE.md  CHANGELOG.md  LICENSE
bin/        init · check-manifest · self-test
content/    lib/rasalearn/ (runtime) · bin/ (learn-broker, learn, check-brain, rasa-bridge, rasa-bridge-mcp)
            doctrine/ · profiles/ · templates/ · settings/ · skills/learn/
seed/       config, lockfile, drafts README, .gitignore for the install target
bench/      vault (CLI) · orbit (API) — built; prism, hearth, ledgerly, mantis, forge — planned
tests/      unit · end-to-end (vault, Orbit) · process-level smoke test
docs/       PLAN · TEST_PLAN · QUICKSTART · STATUS
```

Pure Python 3 standard library. `bin/self-test` runs everything.

## Canon

Brains are Elements authored by an Element at runtime, which canon does not
define yet: see the task **SA-0XX "Tenant-local authored Elements"** (filed in
`RasaOS/canon` on branch `claude/nifty-fermat-1vhvcq`). In a first-party tenant
the brain names (`rasa.domain.learned.<id>`) already satisfy ELEMENT_CONTRACT §3.

License: Apache-2.0.
