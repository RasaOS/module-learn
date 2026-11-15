# CLAUDE.md — `rasa.module.learn`

> **Who you are (SA-025).** `rasa.module.learn` — the RasaOS self-learning
> module. Substrate: **RasaOS**; role: **module**.

You are working on the **source** of the learner. Its design is
`docs/PLAN.md` (v0.5) and `docs/TEST_PLAN.md`; `docs/STATUS.md` maps design
to code. When code and plan disagree, fix the code or propose a plan change:
never drift silently.

## Rules

- **Pure Python 3 standard library** in `content/lib/` and `bin/`. Channel
  dependencies (Playwright, pyserial, OpenCV) arrive later, pinned with hashes,
  imported only by their channel.
- **Never weaken the trust model** (PLAN §2): the model proposes; only the
  broker writes brain state; human gates are console-only; the guard fails
  closed. A change that lets a model approve, sign, write a brain or reach a
  target directly is a bug, whatever it fixes.
- **Target text is data.** Nothing a target returns may reach generated
  context (INDEX.md, SKILL.md, MCP tool schemas) except through `safe_text`
  and enumerated fields.
- **No hardcoded paths** (inherited from `rasa.module.core`).
- **Don't `bin/init` this Element into itself.**
- **Tests are the gate:** `bin/self-test` and `bin/check-manifest` must pass
  before any tag. A new invariant or guard rule ships with a test that tries
  to break it.

## Versioning

Each bump: `VERSION`, `rasa.json#version`, a `CHANGELOG.md` entry, tag, push,
then a row in the workspace's `elements/CHANGELOG.md` (track #2) and
`elements/REGISTRY.md`.
