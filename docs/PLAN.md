# `rasa.module.learn` — design plan

> **Status:** DRAFT v0.5 (2026-11-15).
> - **v0.5** folds in an independent adversarial review of the v0.4 additions:
>   13 findings, B-01…B-13, all accepted; resolutions in **§24**.
> - **v0.4** added the **API learner** (§22), the **bridge** (§23), and the
>   media and monitor profiles.
> - **v0.3**, below, is the hardened base.
>
> **Previous status line:** DRAFT v0.3, hardened (2026-11-15). This is a working plan staged
> in tenant `docs/`, following the `docs/canvasos/` precedent. The parts that
> belong in canon travel through [`CANON_TASK_STAGED.md`](CANON_TASK_STAGED.md);
> nothing here is canon until that task locks. The test programme is in
> [`TEST_PLAN.md`](TEST_PLAN.md).
>
> **History.**
> - **2026-12-09:** D11 added (ffmpeg-first for the media profile). §20 P2a-core's gate is amended to match.
> - **v0.1:** brainstorm (chat).
> - **v0.2:** holes filled (§17) and checked against canon.
> - **v0.3:** two independent adversarial reviews folded in: 15 safety and
>   security findings (S-01…S-15) and 15 integrity and design findings
>   (D-01…D-15). Their main point was that v0.2's trust anchor was **inside
>   the model's reach**: the model could run the approval verb, recompute the
>   digests, and reach the target with its own tools. v0.3 moves authority
>   into a **broker** that the human starts and the model cannot reach (§2).
>   Every finding is mapped to its resolution in §18.

---

## 0. Decisions already made

Made with the user on 2026-11-15. Don't reopen these in passing.

| # | Decision |
|---|---|
| D1 | **One module**: `rasa.module.learn`. It is domain-agnostic: you tell it what to learn, and it learns to operate it. |
| D2 | Each thing learned is a **brain**: its own folder, structured as an Element with its own `rasa.json`. |
| D3 | A brain is a **`domain`-kind Element with shape `learned`**. The learner is the module. The reasons are in §19.1; the brainstorm's "modules must be domain-neutral" argument turned out to be a `module-tasks` convention, not canon. |
| D4 | **Elements may create Elements.** This needs a canon amendment (staged). |
| D5 | Learning follows a **strict ladder**: each rung is gated on evidence from the one before. Every gate pass is stamped and versioned. |
| D6 | **Data isolation per brain.** Brains load on demand, and a new brain can build on everything already learned. |
| D7 | **Prove it on software first, then hardware.** It isn't called agnostic until it has worked on very different targets. |
| D8 | **Phase 1 includes the trust foundation**: the broker, console, signatures, WAL and skill sandbox. They are not retrofitted later. |
| D9 | **In this tenant each brain is its own local git repo**, because `elements/*` is git-ignored here (§16.2). It is never pushed unless promoted. |
| D10 | **The API learner is the priority profile** (§22). Every graduated brain gets a **bridge** (§23): deterministic, AI-free access to what it learned, shared by human operators, AIs, services and automations, separately or together, all through the same guard. The **only** exception is a console-initiated **export** (§23.5, §24), which deliberately leaves the guard. |
| D11 | **ffmpeg-first for the media profile** (2026-12-09, approved in chat). The `media` profile (§22.2) is built against **ffmpeg on the `shell` channel**, measured by pure-standard-library instruments validated on **synthetic fixtures with analytic ground truth**, before the Prism bench. Scoring follows TEST_PLAN example 6's real-world leg: bridge quality, not learning purity. Prism and its api-profile exam follow. Reason: ffmpeg is one dependency that is already everywhere, and the first useful brain matters more than the learner's exam order. |

---

## 1. Scope

**In scope:** operating things that have **controls** and **observable
effects**, such as physical devices, websites and web apps, desktop
applications, command-line tools and HTTP APIs.

**Out of scope:**
- Open-ended skill or judgment.
- Learning from a dataset with no operable target.
- The model acting as a real-time controller (§3.4).
- Any target the operator isn't authorized to operate (§13).

---

## 2. Trust model

v0.2 trusted the model to call its own tools honestly. Nothing enforced that,
so v0.3 starts by saying who is trusted with what.

### 2.1 Principals

| Principal | Trusted for | Can do | Cannot do |
|---|---|---|---|
| **Human teacher** | authority | sign the charter, approve, attest, answer gate questions, break leases, reconcile, accept changed files, approve generated text | (no limits) |
| **Broker** (`learn-broker`) | enforcement | the **only** writer of brain state; owns the channels, the guard, the keys, the leases, the skill sandbox and the **console** | invent authority: it records human decisions, it doesn't make them |
| **Model** (the Claude Code session) | proposals only | request observes and acts, propose facts and classes, draft skills, ask questions, all through the `learn` client over a local socket | approve, sign, write brain state, or reach a target directly |
| **Targets** and everything they emit | nothing | be observed | grant anything: their content is data (§8.6) |
| **Generated skills** | nothing | run inside the broker's sandbox and call channels over IPC | touch the network, devices or files outside their sandbox |

**The console** is the broker's own terminal, started by the human. Approvals
are typed **there**, not in chat. The broker renders every approval prompt
from **canonical arguments** (never from the model's prose), signs the result,
and records it. A "yes" typed in chat is recorded only at evidence rank
`inferred` and grants nothing.

### 2.2 Separation tiers

| Tier | When | How the model is walled off |
|---|---|---|
| **S, software** | P1–P2: local bench targets, sandbox or staging accounts | The broker runs as the same OS user but **outside** Claude Code. Claude Code is configured (in **user or managed** settings, never project settings alone) as in the table below. |
| **H, hard** | **Required** for hardware (P4), any real account or production host, and any shared machine. Recommended for P3. | The broker runs as a **separate OS user** (or in a container) that owns the device files, the keys and the target credentials. The model's user has **no OS access** to any of them. Claude Code's own security guidance recommends this: secrets belong to a separate OS user or container that the session can't reach. |

**Tier-S Claude Code controls.** These setting names come from the Claude
Code docs read on 2026-11-15. P1 entry checks (§21) re-verify them on the
installed version.

| Control | Setting / mechanism | Blocks |
|---|---|---|
| Sandbox on and mandatory | `sandbox.enabled: true`, `sandbox.failIfUnavailable: true`, `sandbox.allowUnsandboxedCommands: false` (managed) | the model escaping the sandbox with `dangerouslyDisableSandbox` |
| No reading broker state or targets | `sandbox.filesystem.denyRead`: broker state dir, bench/target dirs | forging signatures; running the target directly |
| No writing brain state | `sandbox.filesystem.denyWrite`: `elements/domain-learned-*/`, `.claude/learn/` (except `drafts/`) | hand edits to brains |
| The built-in file tools run **outside** the sandbox | `permissions.deny`: `Read(…)` / `Edit(…)` on the same paths (a Read deny also blocks Edit and Write) | the same, via the Read/Edit tools |
| No direct network to targets | `sandbox.network.deniedDomains`: the charter's hosts; deny rules / hooks for WebFetch and browser or computer-use MCP tools against charter targets | bypassing the guard (S-02) |
| Settings can't be loosened | `permissions.disableBypassPermissionsMode: "disable"` (managed); settings files are protected paths | the model weakening its own walls |

**What tier S cannot stop:**
- **Device files** aren't covered by the documented sandbox, which is why
  hardware requires tier H.
- **Hooks and MCP servers** run outside the sandbox.
- **A human approving a settings change** they didn't read.

These are stated limits, not hidden ones.

### 2.3 What is guaranteed, and under what assumptions

| # | Guarantee | Holds when |
|---|---|---|
| G-a | No action reaches a target except through the broker and its guard | tier-S controls are in force, or tier H |
| G-b | No approval, attestation or charter change exists without a human at the console | the console terminal is the human's, and the model can't read the broker's keys |
| G-c | Any brain-state change not made by the broker is **detected**, and the guard **fails closed** on it | same as G-b |
| G-d | Target content can't grant authority, risk class or a rung | always: only signed console records can |
| G-e | Generated skills can't reach the world except through channels | the skill sandbox is available (§3.3); without it, skills don't run |

**Out of scope:** a local user with full privileges deliberately rewriting
everything. Only remote history catches that: signed checkpoints that were
committed and pushed. The plan says so plainly instead of claiming more.

---

## 3. Architecture

```
  ┌───────────── human's terminal ─────────────┐     ┌──── Claude Code session (sandboxed) ────┐
  │  learn-broker  (trusted, tier S or H)      │     │  model                                   │
  │   console     ◄── approvals typed here     │     │   └─ learn  (client; untrusted)          │
  │   guard       ◄── every act checked        │◄────┼──── unix socket: requests only ──────────│
  │   ledger      ◄── single writer, WAL, sign │     │   drafts/  (the only place it writes)    │
  │   leases      ◄── host-global, fenced      │     └──────────────────────────────────────────┘
  │   skill sandbox (bwrap / sandbox-exec)     │
  │   channels: shell http browser serial      │──────► targets   (reachable ONLY from here)
  │             desktop camera                 │
  └────────────────────┬───────────────────────┘
                       │ writes + signs
                       ▼
  <project>/elements/domain-learned-<id>/   brains (Elements; generated data)
```

### 3.1 Parts of the learner

All of these ship in one module, forked from `rasa.module.core`.

| Part | Role | Trust |
|---|---|---|
| `learn-broker` | daemon: channels, guard, ledger, keys, leases, sandbox, console | trusted |
| `learn` | thin client the model uses; every verb is a request to the broker | untrusted |
| `check-brain` | offline verifier; uses only the broker's **public** key | read-only |
| broker **core** | keys, ledger, guard decisions, leases, credential injection at egress. **Parses no hostile input.** (B-08) | trusted, minimal |
| broker **workers** | front doors (CLI, MCP, local HTTP), the webhook receiver, spec, YAML and GraphQL parsers, media instruments. They run in the §3.3 sandbox, hold no keys, and talk to the core through one narrow call: `execute(principal_token, op_id, canonical_args)` (B-08) | untrusted |
| bridge gateway | the core's `execute` path plus the fixed learner runtime that reads each brain's **manifest** (data) (§23, B-02) | trusted (core) |
| `profiles/` | per-medium learning knowledge: `cli`, `api`, `media`, `monitor`, `web-ui`, `device` (§22) | guidance + codegen templates |
| `doctrine/` | how Claude learns: the ladder, evidence, safety, asking questions | guidance |
| `templates/` | brain, charter and skill skeletons | data |

The tooling is pure Python 3 standard library, following `check-tasks`, plus
`ssh-keygen -Y` for signatures (it ships with OpenSSH on macOS and Linux).
Channel dependencies (Playwright, pyserial, OpenCV) are **pinned with hashes**
in the learner release. They are installed only by an operator command run
outside the session, and a channel refuses to load a mismatched version.

### 3.2 Layer rules

1. **Only the broker touches targets.** In tier S this rests on the §2.2
   controls; in tier H the OS enforces it.
2. **Only the broker writes brain state.** The model writes only to
   `.claude/learn/drafts/`, and submits drafts through `learn`.
3. **A brain reads another brain only through `requires`**, and only its
   public surface (`content/`). The broker resolves cross-brain citations
   read-only.
4. **The guard is in the broker**, and skills run in the broker's sandbox, so
   generated code can't bypass it.
5. **Learning never modifies the learner.** The learner changes only through
   its own release process. (This mirrors canon SA-014 SH-001: no runtime
   self-modification.)

### 3.3 The skill sandbox

- **Isolation.** Skills run under bubblewrap (Linux) or sandbox-exec (macOS):
  - no network namespace;
  - `/dev` limited to `null` and `urandom`;
  - the brain mounted **read-only**, plus a tmpfs scratch area;
  - one IPC socket to the broker, which is the only way out.
- **Language and imports.** P1 skills are Python only, with an **import
  allowlist** (stdlib subset plus the `learn` SDK). The import checks (I-22)
  are a lint and defence in depth. **The sandbox is the control.**
- **Digest check before every run.** The skill's digest must equal the digest
  stamped at rung 8. An edited skill is refused and drops back to rung 8.
- **No sandbox, no skills.** If the sandbox mechanism is unavailable, skills
  don't run (G-e).

### 3.4 Real-time work: Claude writes controllers, it doesn't run in the loop

The model makes decisions over seconds; devices need milliseconds. Anything
time-critical is a skill or driver that runs **in the broker's sandbox**.
Claude supervises, chooses skills, reads results and rewrites skills.
Physical safety layers are in §15.

---

## 4. Channels

### 4.1 Contract

| Method | Meaning | Required |
|---|---|---|
| `discover()` | list candidate targets on this channel | yes |
| `connect(target)` | open a session; **verifies the live unit fingerprint** (§12.5) | yes |
| `observe(probe)` | read without changing state; at rungs 1–4 only the channel's **passive probe kinds** are allowed (§4.2) | yes |
| `snapshot(scope)` | capture state for a declared scope, compared with the brain's snapshot schema (§5.3) | yes |
| `act(action, args)` | change state; guard first, **act-time target re-verification** second (§4.3), journalled (§9.3) | yes, except camera |
| `settle(action)` | wait out the action's declared settle policy (k × the measured effect latency), then confirm with a second snapshot | yes |
| `events(cursor)` | unsolicited frames and pushed state | optional (push targets) |
| `reset()` | restore a known state (VM/DB restore, sandbox copy, simulator reset, device home); **verified at rung 3** | optional, but needed for unattended rung 6–7 trials |
| `halt()` | stop everything now | yes |

**Base-class duties for every channel:**
- **Redaction.** Before any result is returned to the model **and** before
  anything is written, the channel removes:
  - denylisted headers (`Authorization`, `Cookie`, `Set-Cookie`, …);
  - **known secret values**, replaced with `{{secret:NAME}}`;
  - the charter's redaction set;
  - personal data matched by detectors (P2).
- **Size caps** on every result.
- **Content-hash naming** for every artifact.

### 4.2 Passive probe kinds (rungs 1–4)

| Channel | Allowed before rung 5 |
|---|---|
| `shell` | `--help`/`-h`/`help <sub>`, `--version`, `man`, reading charter-listed doc paths. **Running an unknown subcommand counts as an act.** |
| `http` | fetching charter-listed doc URLs (an OpenAPI document, for example), and `GET` on charter-listed paths only |
| `browser` | loading charter-listed entry URLs; reading the DOM and accessibility tree. **No clicks, no form submits, no navigation to other URLs.** |
| `serial` | catalogue-marked read-only opcodes for an **identified** protocol. For an unknown protocol: **human demonstration only** (§12.2) |
| `desktop` | screenshots and the accessibility tree; **no input events** |
| `camera` | everything (sense-only) |

### 4.3 Per-channel guards

| Channel | Guard rules | Phase |
|---|---|---|
| `shell` | runs inside a **copy-on-write sandbox** whose `reset()` restores it; binary allowlist = the charter target only; arguments passed as an argv array (no shell interpolation); environment scrubbed; **network off**; cwd jail; timeout and output caps; snapshot scope = the sandbox's file tree | **P1** |
| `http` | every request checked against the host allowlist; **no cross-host redirects**; DNS resolved once and the IP pinned; loopback, RFC 1918, link-local and metadata addresses blocked unless the charter lists them; learner-level rate ceilings (the charter can only lower them); automatic pause on 429/5xx bursts; `Retry-After` honoured | P2 |
| `browser` | **all** page-originated requests intercepted against the allowlist (fetch, XHR, redirects, websockets, downloads); a **fresh ephemeral profile** per brain; **act-time identity re-verification**: the control's stored signature (role, accessible name, URL pattern, form method/action) must match the live element. A mismatch is treated as unknown, which means irreversible. Resulting requests are checked against allowlisted method + path. | P2 |
| `serial` | exclusive open (`TIOCEXCL`); kinematic bounds (§15); watchdog; tier H | P3/P4 |
| `desktop` | above `observe`, only accessibility-element actions in an allowlisted, **focus-verified** app; **never raw coordinates** | P5+ |

### 4.4 Secrets

- **Binding.** The charter binds each secret: `NAME → host, header or field,
  scheme`.
- **Resolution.** The broker resolves only declared names, only for that host,
  only over TLS (or the bench's loopback), and only from **the broker's own
  store**, never the process environment.
- **Scrubbing.** Values are scrubbed from every result (§4.1).
- **No secret requests from targets.** A target's request for a secret ("send
  X-Debug-Token: {{secret:GITHUB_TOKEN}}") has no binding, so it resolves to
  nothing.

---

## 5. The ladder

### 5.1 Rungs, events and the working rung

A brain's history is a hash-chained list of **stamp events**, and its rung is
**computed by replaying them**. The rung number means "highest rung passed".
The "risk allowed" column applies to the **working rung** (rung + 1), and
every observation records the `working_rung` it was taken at.

| Event | Effect |
|---|---|
| `pass r [control]` | rung r passed (brain-level, or for one control) |
| `inherit r {from}` | a class brain takes its rung from its source instances (§5.6) |
| `reopen r {cause}` | the rung becomes r−1; work resumes at r |
| `suspend {cause}` / `resume` | health state; no rung change |
| `charter {version, digest}` | charter approved or amended (§13) |
| `migrate {from, to}` | learner schema upgrade |
| `retire` | permanent, read-only |
| `reconcile {old, new, reason}` | a **human-signed** acceptance of changed files |

**Rungs 0–3 are per brain**, and per channel where several are used. Adding
a channel reopens rung 1 *for that channel only*. **Rungs 4–8 are per
control** (and per skill, at 8). The brain's rung is the **minimum** over
the controls in its charter scope. Demotion therefore hits only what
actually failed.

### 5.2 The rungs

| # | Rung | Risk at this working rung | Gate: evidence required to pass | Verified by |
|---|---|---|---|---|
| 0 | **Charter** | none | Charter complete (§13) and **signed at the console** | human |
| 1 | **Locate** | passive | Target reachable on an allowed channel; fingerprint draft with fields tagged `unit` / `type` | broker |
| 2 | **Identify** | passive | Fingerprint recorded; INDEX searched for related brains; docs ingested as **hypotheses** | broker (human if ambiguous) |
| 3 | **Connect** | passive | Read-only session stable N times; **snapshot schema** built (§5.3); `reset()` verified if declared; for physical targets, **hardware e-stop tested** (§15) | broker |
| 4 | **Map** | passive, plus demonstration | Every in-scope control has **existence** evidence (help text, a DOM node, a spec path, a demonstration). Coverage is measured against the channel's enumerator (parsed help, OpenAPI paths, interactive DOM nodes) with explicit exclusions, **or co-signed by a human** | broker / human |
| 5 | **Classify** | passive | Every control classed (§6); `reversible-candidate` pairs (control + named undo) **approved**; snapshot scope and volatile set **signed**; a human **attests "no effects outside the snapshot"** for every reversible candidate; never-reversible categories applied | human |
| 6 | **Probe** | reversible-candidate, **in sandbox or after reset only** | Each candidate tried ≥N times; effect logged; **undo verified** under the signed schema (`undo_under: <schema digest>`); if an undo fails, the control is reclassified irreversible and the brain halts with an open finding | broker |
| 7 | **Model** | reversible | **Prediction records** are written before each act (§8.3). Only **non-null** predictions count, and the model must beat a "no change" baseline by a margin. Trials must **cover the declared argument range**. The pass bar is a **Wilson 95% lower bound** ≥ threshold, and no findings may be open. | broker |
| 8 | **Skills** | bounded | Each skill has `skill.json` (actions used, facts used, **declarative postcondition**). The broker evaluates the postcondition on snapshots: it must be **false before and true after** (no vacuous tests), across K runs from **≥2 distinct start states**. The skill digest is stamped. | broker |
| 9 | **Task** | bounded, plus per-action-approved irreversible | The charter finish line is met on the real target; the human **signs** the result, and **approves the exact generated text** (INDEX line, SKILL.md) | human |
| 10 | **Maintain** | as rung 9; **observe-only for physical targets** | Ongoing per-control sliding windows (§11.2). This rung is never "passed"; it is a state. | broker / human |

**Defaults and floors.**

| Parameter | Default | Floor (learner-enforced) |
|---|---|---|
| N (probe trials) | 5 | 3 |
| M (non-null prediction trials) | 20 | 10 |
| Rung-7 bar (Wilson 95% lower bound) | ≥ 0.80 (20/20 gives 0.84; 19/20 gives 0.76) | ≥ 0.70 |
| K (skill runs) | 5 | 3 |
| Maintain window W | 50 | ≥ M |

A charter may **raise** these values. Changing a floor is a learner release.

### 5.3 The snapshot schema

`content/model/snapshot-schema.json` is broker-owned and gives a comparator
for each field:

| Comparator | Use |
|---|---|
| `exact` | the default |
| `numeric±tol` | sensor noise, encoders |
| `normalize` | e.g. whitespace, case |
| `set` | unordered collections |
| `ignore` | timestamps, CSRF tokens, animation frames |

**Rules:**
- **Tolerances and ignores need evidence.** Every `numeric±tol` or `ignore`
  entry must cite **≥2 idle snapshot pairs** (no action in between) that show
  the variation. A tolerance is k × the observed idle spread. These entries
  are **frozen at rung 5** by the human's signature.
- **Ignored fields can't be used.** An ignored field can't be the subject of
  a fact, a prediction or a bound. The broker warns when the ignored fraction
  exceeds a cap.
- **Snapshots are channel-level wherever possible**: a file-tree diff for
  shell, a database or HTTP state read for http, the DOM for the browser. They
  are **never** produced by calling target commands whose side effects are
  unknown. (This closes the `vault ls` loophole: `ls` bumping a counter file
  shows up in the file-tree diff.)
- **Changing the schema reopens rung 3** and re-verifies every
  `reversible` claim made under the old digest.

### 5.4 Bootstrap: how the first trial of an unknown control is allowed

Reviewers caught v0.2 deadlocking here (D-05) and leaking here (S-05). The
rule:

1. **Rungs 1–4 use only passive probes** (§4.2). Existence evidence is
   enough to map a control.
2. At rung 5 the model **proposes** a class for each control, and the human
   **approves** it at the console.
   - A control whose effect is unknown can only be `irreversible` or
     `reversible-candidate`.
   - A candidate is approved **as a pair** (the control plus its undo). The
     undo shares the candidate status **for that pairing only**.
3. **The first execution** of any candidate happens **only** in a restorable
   context: the shell copy-on-write sandbox, a verified `reset()`, a sandbox
   account, or the simulator. Otherwise it needs a per-action token.
   - Each control has a **probe budget**.
   - A failed undo means the control becomes irreversible automatically, the
     brain halts, and a finding is opened.
4. **Never-reversible categories**, whatever the snapshots show: messaging and
   notifications, payments and billing, publishing externally visible
   content, external callbacks and webhooks, physical contact. These are
   `irreversible`, or `bounded` within typed predicates in a sandbox.

### 5.5 Composite brains

A composite has no channel of its own and `requires` other brains. It gets:
- **Its own rung 5.** Composition can create new risk: `move` (bounded) plus
  `open` (reversible) can add up to "drop the part on the floor". Each
  composed skill defaults to **irreversible** until the human classifies it.
- **Its own rung 8:** imported skills **re-pass rung 8 locally**, in the
  sandbox.
- **Rungs 9 and 10.**

Rungs 1–4, 6 and 7 are satisfied by dependencies that are healthy at rung ≥8.
The composite inherits the strictest ceiling. Its suspension is **derived**
at act time (§11.3), never written into it.

### 5.6 Class → instance inheritance

- A **class** brain has no channel. Its rung comes from an `inherit` event:
  the **minimum** rung of its source instances, **capped at 7**, and
  re-evaluated whenever a source is demoted.
- When an instance requires a class, the class's facts and classifications
  arrive as **rank-3 hypotheses** (§8.2). The instance passes **rungs 4 and
  7** by **verifying** them: a map check, then predictions on the instance.
- **Rungs 5 and 6 are never skipped for an instance.** Classification and
  undo checks are always done locally, because a poisoned or simply wrong
  class must not carry `reversible` across.
- How much faster an instance learns this way is measured on rungs 4 and 7
  ([`TEST_PLAN.md`](TEST_PLAN.md), example 4).

---

## 6. Risk classes and approvals

### 6.1 Classes

Order: `observe < reversible-candidate < reversible < bounded <
irreversible`. Every control has exactly one class.

| Class | Meaning | Usable at working rung |
|---|---|---|
| `observe` | **Demonstrated** to cause no change under the signed snapshot schema | 1+ (passive kinds only, until rung 5) |
| `reversible-candidate` | approved pair, undo not yet verified | 6, in a restorable context only |
| `reversible` | undo **verified** under the current schema digest, plus a human "no outside effects" attestation | 6+ |
| `bounded` | may not be undoable, but harm is capped by **typed bound predicates** (§6.2) **approved at rung 5** | 8+ |
| `irreversible` | everything else, **including unknown and unclassified** | needs a per-action or standing approval |

**Fail closed.** Unclassified means irreversible. A failed act-time identity
re-verification means irreversible. A bound outside the sampled range is
clamped (§6.2).

### 6.2 Typed bounds (closed set)

Bounds are predicates from a **closed set**, stored in the signed charter.
The guard enforces only these, so prose such as "test site only" carries no
force.

| Predicate | Example |
|---|---|
| `range(arg, lo, hi)` | joint 2 ∈ [−40°, 60°]; amount ≤ 100 |
| `enum(arg, values)` | `env ∈ {staging}` |
| `host_in(list)` | `staging.example.test` |
| `account_is(fingerprint)` | the test account only |
| `rate(n, window)` | ≤5 per day |
| `kinematic(v_max, a_max, i_max, box)` | physical targets (§15) |
| `path_under(arg, root)` / `path_not_under(arg, root)` | media outputs only under `/out`; never under `/originals`. Checked on realpath, no symlinks, `st_nlink == 1`, outputs opened `O_NOFOLLOW \| O_EXCL` (B-12) |
| `state_in(field, lo, hi)` | the **resulting** state must stay in an envelope, checked on a fresh observation before each automated fire (B-06) |
| `account_is(fingerprint)` + `env(sandbox\|production)` | API account identity and environment, re-verified before every non-observe act (B-05) |

A `range` bound is **clamped to the argument range actually sampled** at rung
7: you can't approve more than was tested.

### 6.3 Approval tokens

A token is a **signed** record in `.state/approvals.jsonl`:

```json
{ "id": "apr-0007", "brain": "rasa.domain.learned.orbit-api", "action": "contacts.delete",
  "args": { "sha256": "…" } ,  "target_unit": "sha256:…", "account": "sha256:…",
  "charter_version": 3, "expires": "2026-11-15T18:00:00Z", "nonce": "…",
  "max_uses": 1, "consumed_by": ["obs-000412"], "sig": "…" }
```

- **Args are bound.** The token covers either an exact canonical-argument hash
  or a typed predicate. A token for "delete draft 17" can't be replayed for 18.
- **The human sees canonical arguments.** The console prompt is rendered by
  the broker from those arguments.
- **Standing approvals** (P2+) are tokens with a predicate, a `rate` and an
  expiry. They are approved at rung 5 and **re-confirmed at rung 9**.
- **In P1, irreversible actions are always denied.**

---

## 7. Brain anatomy

```
<project>/elements/domain-learned-<id>/
  rasa.json             $schema · kind: domain · rasa.shape_pattern: learned · rasa.authored_by
  VERSION  README.md  CLAUDE.md  CHANGELOG.md  .gitignore      (EC §4 required; broker-generated)
  CHARTER.md            signed charter (frontmatter carries version + signature id)
  content/              ── public surface: what other brains may read ──
    model/
      facts.jsonl           structured facts (§8.4)
      findings.jsonl        open/resolved surprises
      snapshot-schema.json  comparators + idle-pair citations (§5.3)
      actions.json          controls: class, undo, bounds, identity signature, provenance
    skills/<name>/
      skill.py  skill.json  SKILL.md (template-rendered)
  observations/         ── private ──
    chain.jsonl         hash chain of record hashes (committable)
    records/<hash>.json record contents, redacted (gitignored; can be tombstoned)
    artifacts/<hash>.*  screenshots, captures (gitignored); manifest.jsonl lists them
  .state/
    stamps.jsonl        stamp events, hash-chained
    checkpoints/        broker-signed checkpoints (ssh-keygen -Y) at each stamp
    approvals.jsonl     signed tokens + consumption
    deps.lock           content digests of required brains' public surfaces
    txn/                write-ahead journal (empty when consistent)
```

- **`content/`** satisfies EC §4, which requires it for domains, and is the
  clean public boundary for layer rule 3.
- **Leases are not in the brain.** They live in the broker's host-global
  store (§12.4).

**`rasa.json` example** (the rasa-tenant case; publisher `rasa`, see §16):

```json
{
  "$schema": "https://rasa-os.github.io/schema/rasa.schema.v1.json",
  "contract_version": "1.3.0",
  "name": "rasa.domain.learned.arm-so101-bench2",
  "version": "0.3.0",
  "kind": "domain",
  "description": "Learned brain: the SO-101 arm on bench 2.",
  "capabilities": ["arm-so101.home", "arm-so101.move-to", "arm-so101.grip"],
  "permissions": ["device:serial"],
  "requires": {
    "elements": [
      { "name": "rasa.domain.learned.arm-so101", "version": ">=1.2.0 <2.0.0" },
      { "name": "rasa.module.learn",             "version": ">=0.1.0 <1.0.0" }
    ]
  },
  "rasa": {
    "shape_pattern": "learned",
    "authored_by": "rasa.module.learn@0.1.0",
    "learned": {
      "schema": "rasa.module.learn/0.1",
      "brain_type": "instance",
      "channels": ["serial", "camera"],
      "fingerprint": [
        { "field": "usb_vid_pid", "value": "1a86:7523",       "strength": "type" },
        { "field": "bus_ids",     "value": [1,2,3,4,5,6],     "strength": "type" },
        { "field": "calib_hash",  "value": "sha256:…",        "strength": "unit" }
      ]
    }
  }
}
```

Notes on the example:
- **No `rung` or `state` field.** Both are *derived* from `stamps.jsonl`, so
  they can't drift from it.
- **Capabilities use the class id** (`arm-so101.*`), because canon uses
  capabilities as composition labels (Spec §9.4).
- **Explicit ranges** (`>=X.Y.Z <(X+1).0.0`), never caret ranges (§10).
- **No `source`.** A brain has no org repo (§16).

---

## 8. Evidence model

### 8.1 Records

`observations/chain.jsonl` holds one line per record:
`{seq, kind, hash, prev}`. The contents live in `records/<hash>.json`, so
they can be **tombstoned** (redacted after the fact) without breaking the
chain (S-10).

| Kind | Written when |
|---|---|
| `observe` | passive probe or snapshot |
| `act-intent` | **before** the channel call: guard decision, token consumed, fsynced |
| `act-result` | after the call: post-snapshot reference, settle timing |
| `prediction` | **before** the act it predicts (§8.3) |
| `skill-run` | a rung-8 or production skill execution, with the postcondition result |
| `guard-deny` | a refused act |
| `human` | a signed console record (approval, answer, attestation, demonstration) |
| `doc` | an ingested document passage |
| `reconcile` | a human-accepted change to files |

**An `act-intent` without an `act-result`** means the outcome is unknown. The
broker forces a snapshot, marks the evidence tainted, and opens a finding.

### 8.2 Evidence ranking

| Rank | Source |
|---|---|
| 1 | `measured`: a snapshot diff, response body or encoder reading recorded by the broker |
| 2 | `human`: a **signed** console record |
| 3 | `doc`, and inherited class facts |
| 4 | `inferred`: the model's reasoning, and unsigned chat answers |

Facts backed only by ranks 3–4 are **hypotheses**, and skills can't use them.
When rank 1 contradicts a documentation fact, rank 1 wins, and the
contradiction is recorded as a finding.

### 8.3 Prediction records

```json
{ "kind": "prediction", "for_act": "obs-000230", "action": "joint.3.move",
  "args": { "delta_deg": 5 }, "field": "joint.3.pos",
  "predicted": { "delta": 5.0, "tol": 0.6 }, "null_prediction": { "delta": 0 } }
```

**Gate 7 is recomputed** from these records by `check-brain` (I-12): the
model's metrics are never trusted as reported.

### 8.4 Structured facts

```json
{ "id": "fact-0042", "subject": "joint.3", "relation": "effect-sign",
  "value": "+ → elbow flexion", "tolerance": null,
  "cites": [ { "brain": "self", "obs": "obs-000231", "hash": "sha256:…" } ],
  "origin_rung": 6 }
```

- **Relations** come from a closed set: `effect-sign`, `magnitude`, `range`,
  `precondition`, `latency`, `identity`, `undo`. Free text is allowed only
  for hypotheses.
- **`status` and `best_source` are not stored.** `check-brain` recomputes
  them from **relevant** citations only: acts on that subject whose
  before/after diff on that field matches the claim.
- **Citations are `{brain, obs, hash}`**, so class facts can cite their
  instances' records. Promoted brains carry `evidence: hash-only` (§16.4).

### 8.5 Artifacts and retention

- **Storage.** Artifacts are named by content hash, redacted before they are
  written, and **gitignored**. `manifest.jsonl` records each hash, size and
  redaction flag.
- **Pruning.** Artifacts cited by facts **or stamps** are kept; the rest can
  be pruned after a gate passes.
- **Missing files.** On a clone where an artifact is absent, `check-brain`
  warns that it is "unverifiable here" instead of failing.

### 8.6 Observed content is data, never instructions

- **Pages, responses, documents and device output** can contain
  instruction-shaped text. The doctrine treats it as data.
- **G-d makes that safe even when the model is fooled.** No observed text can
  grant a class, a token or a rung, because only signed console records can.
- **Persistent injection** (S-08) is closed by §12.1: generated context files
  never copy target strings verbatim.

---

## 9. State integrity

### 9.1 Single writer, with signatures

- **The broker is the only writer.** Brain folders are write-denied to the
  model (§2.2).
- **Per-record hashing.** Each record is hashed into `chain.jsonl`. The broker
  also keeps an **HMAC** per record, with a key only the broker holds, and
  verifies it on every read it relies on (online).
- **Signed checkpoints.** At every stamp event the broker writes a
  **checkpoint**:
  `{brain, stamp_seq, log_head {seq, hash}, digests of every broker-owned file, charter digest}`.
  It signs this with `ssh-keygen -Y sign -n rasa-learn` using its own key.
  - The **public key** lives at `.claude/learn/broker.pub` (committed), so
    `check-brain` verifies offline with `ssh-keygen -Y verify`.
- **What the guard checks.** On **every act**, the guard re-hashes
  `actions.json`, the charter, `approvals.jsonl` and `facts.jsonl` against
  the latest checkpoint plus journal. On any mismatch it **fails closed**.

### 9.2 No laundering

- `check-brain` **never writes**: there is no `--fix` and no
  `--refresh-digests`.
- A missing or unparseable checkpoint is an **error**, never a re-seed.
- The only way to accept a changed file is the **console** verb
  `reconcile --reason`. It writes a signed `reconcile` record with the old
  and new digests.
- **What this does and doesn't catch.** Local checks catch accidental and
  careless edits, and anything the model can do in tier S or H. A deliberate
  rewrite by a fully privileged local user is caught only against
  **committed and pushed** checkpoints (§2.3).

### 9.3 Atomicity and crashes

- **Write lock.** Every mutating operation takes the brain's write lock, held
  only around persistence, never across channel I/O.
- **Write-ahead journal.** `.state/txn/<id>.json` holds all new file contents
  and the expected prior digests. Writes are applied in a fixed order, with
  the **stamp line last** as the commit point. Every operation runs `recover`
  first.
- **Crashes are reported as crashes.** `check-brain` reports an incomplete
  transaction as such, never as tampering, so a power cut doesn't look like
  an attack or demote a brain.
- **Acts are journalled.** `act-intent` (fsynced) comes before the channel
  call and `act-result` after it (§8.1).
- **Git commits are best-effort** after the transaction (P2+), and a failure
  is recorded. In P1 the human commits.

---

## 10. Versioning

The version describes the **public surface** (`content/`, skills,
capabilities, dependencies). The **rung and state describe trust**, and are
derived from the stamps. The two are independent axes.

| Bump | When (aligned with EC §10) |
|---|---|
| none | observations, predictions, rungs 0–7, suspend/resume |
| patch | a new skill (EC: a new skill is a patch); new facts that don't contradict existing public facts |
| minor | a new capability label, a new dependency, a new channel or permission |
| major | breaking: a public fact invalidated, a control removed or reclassified upward, a skill or capability **retired** (removed, not merely suspended), a fingerprint `unit` change (hardware swapped), a site redesign that removes controls, **a bridge operation signature change** (a new required input, a removed or retyped field, a removed operation). Each operation's signature is versioned by digest (B-09). |

- **The 0.x exception doesn't apply.** Major means breaking at every version.
  Brains start at `0.1.0`, and graduation is a **state**, not a version
  number.
- **Dependents use explicit ranges** `>=X.Y.Z <(X+1).0.0`, never caret ranges.
- **Every stamp records its `bump` and a reason.** I-16 recomputes them.
  `VERSION`, `rasa.json#version` and the `CHANGELOG.md` head are written in
  the same transaction.
- **Dependency drift.** `deps.lock` pins the **content digest** of each
  required brain's public surface. Any change, including a patch, marks the
  dependent's affected skills `re-verify`: they re-pass rung 8 before
  their next act.
- **Learner upgrades.** `rasa.module.learn` itself follows normal module
  versioning. A schema change ships with `migrate-brains`, which runs as a
  console verb and records a `migrate` event. **Raising a floor can demote a
  brain.** That is reported, not hidden.

---

## 11. Lifecycle and maintenance

### 11.1 States

```
 learning ──pass 9──► graduated ──(health)──► suspended ──resume──► graduated
     ▲                                            │
     └──────────── reopen r (per control) ◄───────┘          retire ──► retired (read-only)
```

### 11.2 Maintain without flapping

- **Per-control sliding window.** Each control keeps a window of its last W
  predictions.
  - **A single miss** opens a finding and triggers **targeted re-probing** of
    that control. It does not demote.
  - **A control is reopened** (back to its fact's `origin_rung`) only when the
    **Wilson upper bound** of its window falls below the accuracy target,
    i.e. when there is statistical evidence that it has degraded.
- **Whole-brain reopen** happens only on a fingerprint `unit` change, a
  hardware or site identity change, or a charter event.
- **Skills** that use a reopened control are suspended (derived state), and
  other skills keep working.

### 11.3 Derived suspension

Suspension caused by a dependency is **computed at act time** from the
dependencies' states. It is never written into the dependent. One demotion
therefore never fans out into N writes and N commits.

---

## 12. Operation

### 12.1 Loading and recall: generated context is injection-safe

- **`.claude/learn/INDEX.md`** has one line per brain: id, type, channels,
  rung, state, version, and a fingerprint summary.
- **Generated text is built only from enumerated broker-owned fields**: the
  charset is `[A-Za-z0-9 ._:-]` and lengths are capped. A target string (a
  page title, a USB product string, an API name) is **never** copied
  verbatim.
- **`SKILL.md` and `README.md`** are rendered from templates. At rung 9 the
  human approves the **exact text**, and its digest is stamped. I-20 checks
  the digest and scans for instruction-like text.
- **Per-brain skill on graduation.** The broker generates
  `.claude/skills/learned-<id>/SKILL.md` and removes it on suspension or
  retirement. Both actions are derived from the stamp replay.
- **Recall.** At rung 2 the broker searches the INDEX by fingerprint and type,
  and lists related brains to the human.

### 12.2 Human in the loop

- **Questions** go to the **console**, with a schema (multiple choice
  preferred). The answers are signed `human` records.
- **Demonstration mode** is a console verb. The broker **disables `act()`**
  and, for physical targets, **turns torque off** while the human moves the
  target and the channel records.
- **No teacher, no guess.** Learning pauses at any human gate when no teacher
  is present.
- **Presence.** Physical sessions need a per-session signed "human present"
  record (§15).

### 12.3 Budgets

The charter sets wall time, actions, approvals, a per-host rate and physical
wear. The learner sets **ceilings** for hosts that aren't sandboxes, and a
charter can only lower them. When a budget runs out, learning pauses; a
budget is never silently extended.

### 12.4 Leases

- **One store for the host.** Leases live in the broker's **host-global**
  store, keyed by the target's **unit fingerprint**, so a class, its
  instance, a composite and another project's brain for the same device all
  contend for the same lease.
- **Locking.** `flock` plus a **fencing epoch** that the broker checks on
  every act. A session holding a stale lease can't act.
- **Shared buses.** On a half-duplex bus, even an observe write needs the
  lease. Serial ports are opened with `TIOCEXCL`.
- **Composites** acquire every lease they need **at once, in sorted order**,
  or none.
- **Breaking a lease** takes a signed console verb, or the broker seeing the
  holder process die.

### 12.5 Fingerprints

- **Strength tags.** Fingerprint fields are tagged `unit` (unique to this
  physical unit or account) or `type` (shared by every unit of the model).
  `1a86:7523` is a common USB-serial chip, so it is `type`, not identity.
- **Act-time check.** `connect()` and the guard compare the **live unit
  fields**, and `act()` is refused on a mismatch. That way, after a cable
  swap, bench 1's skills can't drive bench 2's arm.
- **Targets with no unit field** need a behavioural fingerprint (for example,
  stored calibration values read back) or a human-attested port-to-unit
  binding for that session.
- **I-18** compares unit fields across brains. Sharing type fields is simply
  what a class is.

---

## 13. The charter

Rung 0 turns "learn to do X" into a signed contract. A vague request produces
a **draft**; the human edits it and signs it at the console.

```markdown
---
charter_version: 1
signed: apr-0001          # console signature record id
---
## Target          what it is and where it lives
## Goal            one sentence
## Finish line     measurable ("tray picked clean 10/10", "post published with image")
## Authorization   I own / am authorized to operate this target. Basis: …
## Channels        allowed channels + allowlists (hosts, ports, devices, binaries)
## Risk ceiling    highest class allowed without a per-action token
## Bounds          typed predicates only (§6.2)
## Standing approvals   (P2+) named actions + typed predicates + rate + expiry
## Secrets         NAME → host · header/field · scheme   (never values)
## Budgets         time, actions, approvals, rate, wear
## Teachers        actor ids allowed at the console
## Redaction       extra fields to mask
## Sandbox         test account / staging host / simulator / reset method
## Out of scope    never touch
## Principals      (v0.5) operator, agent and service ceilings; allowed agent_clients; tier (S/H)
## Auth            (v0.5) issuer, auth hosts, scopes, account fingerprint, env: sandbox|production
## Bridge          (v0.5) enabled front doors, local HTTP origins, agent_output: redacted|tokenized|raw
## Monitor         (v0.5) watches, alerts, wake targets, automations, actuators, rate pools, physical: yes|no
## Inbound         (v0.5) webhook receivers, tunnel (default: none)
## Shared target   (v0.5) yes|no: whether other users also write to this target (B-10)
```

**Amendments** are signed and increment the version.

| Change | Effect |
|---|---|
| Authorization, Teachers, Sandbox or account, Secrets, **removing** a Redaction field, **raising** a budget, rate or ceiling, Bounds, Standing approvals | **reopen rung 5** |
| Adding a channel or host | reopen **rung 1 for that channel** |
| Changing the finish line | reopen **rung 9** only |
| Narrowing scope | no reopen; a `charter` event is still written (so I-15 stays consistent) |
| **Raising** anything in Principals, Auth, Bridge, Monitor or Inbound; changing `env` | **reopen rung 5** and **re-approve bridge exposure at rung 9** (B-13) |

---

## 14. Tooling

### 14.1 Verbs

| Model-facing (`learn`, all requests to the broker) | Human-only (console) |
|---|---|
| `status`, `ladder`, `facts`, `actions`, `history`, `where` | `charter sign` / `charter amend` |
| `new` (creates the brain + draft charter) | `approve` (token), `answer`, `attest` |
| `observe`, `snapshot`, `predict`, `act` | `classify-confirm` (rung 5), `bounds-confirm` |
| `fact propose`, `class propose`, `bounds propose` | `demo start` / `demo stop` |
| `skill submit <draft>`, `skill run` | `text approve` (generated context, rung 9) |
| `climb` (requests a gate evaluation; human gates are queued to the console) | `lease break`, `reconcile`, `retire`, `promote`, `migrate` |
| `ask` (queues a console question), `index`, `recover` | `halt --all` (also available as a sentinel file) |

### 14.2 `check-brain` invariants

Exit codes: 0 = clean, 1 = errors, 2 = can't run. The tool **never writes**.
`--all` also checks the `requires` graph.

| # | Invariant | Phase |
|---|---|---|
| I-01 | EC §9 checklist: valid JSON, name regex (with a "pending G2" warning when needed), kind, VERSION = `rasa.json#version`, no forbidden vocabulary; plus EC §4 required files incl. `content/`, `$schema`, `rasa.authored_by`, shape `learned` | P1 |
| I-02 | The rung (per brain, per channel, per control) equals the replay of stamp events | P1 |
| I-03 | The stamp chain is intact, and every checkpoint signature verifies against `broker.pub` | P1 |
| I-04 | The observation chain is intact up to the last checkpoint's `log_head`; a committed chain is a byte-prefix of the working copy | P1 |
| I-05 | Broker-owned files match the last checkpoint plus journal. **A missing checkpoint is an error.** | P1 |
| I-06 | Every fact is structured; status and `best_source` recompute from relevant citations | P1 |
| I-07 | Every citation `{brain, obs, hash}` resolves, or is a valid `hash-only` | P1 |
| I-08 | Skills use no hypothesis or invalidated fact; every literal action id in `skill.py` is in `skill.json#uses_actions` (AST) | P1 |
| I-09 | Every control has a class; `reversible` has a verified undo under the current schema digest plus an attestation; never-reversible categories are respected; `bounded` has only typed, approved predicates | P1 |
| I-10 | Every `act-intent` has an `act-result` or a resolved unknown outcome; no act exceeds the class allowed at its working rung | P1 |
| I-11 | Every irreversible act, and every bounded act beyond its standing predicate, consumed a valid, unexpired, signed token within `max_uses` | P1 (deny-only) / P2 |
| I-12 | Gate-7 metrics recompute from prediction records: non-null only, beat the null baseline, range covered, Wilson lower bound ≥ threshold | P1 |
| I-13 | Gate-8 recomputes: K `skill-run` records, ≥2 start states, postcondition false before and true after, digest = stamped digest | P1 |
| I-14 | Snapshot schema: every tolerance or ignore cites ≥2 idle pairs; ignored fields are unused; `undo_under` = current digest | P1 |
| I-15 | The charter is signed, and its version equals the last `charter` event | P1 |
| I-16 | The version history recomputes from stamp `bump` records; `VERSION` = `rasa.json#version` = CHANGELOG head | P1 |
| I-17 | The `requires` graph is acyclic; ranges are explicit (no caret); dependencies exist and aren't retired; `deps.lock` digests are current, or the affected skills are marked `re-verify` | P2 |
| I-18 | Fingerprint `unit` fields are unique across brains | P3 |
| I-19 | No secrets: pattern scan plus exact match against known values (via the broker); only charter-bound `{{secret:NAME}}` references | P1 |
| I-20 | Generated context files equal their template render plus the approved-text digest; charset and length caps; instruction-like text scan | P2 |
| I-21 | No symlinks anywhere in a brain; ids match the G2 regex before any path join; artifact names are content hashes; size caps | P1 |
| I-22 | Skills are Python, with imports in the allowlist; no dynamic import, `exec` or `ctypes` (a lint: the sandbox is the control) | P1 |
| I-23 | Artifacts that are present hash-match and are redaction-flagged; absent ones produce a warning; those cited by stamps are retained | P1 |
| I-24 | INDEX and per-brain `SKILL.md` match the stamp replay (exist exactly for graduated brains) | P2 |
| I-25 | No open transaction in `.state/txn/` (one is reported as an incomplete transaction, not tampering) | P1 |

The learner's **own** `check-manifest` includes the domain-neutrality scan
(learner convention, as in `module-tasks`): no target knowledge in the
learner.

---

## 15. Physical safety (gates P3/P4)

Software in the same failure domain as a bug can't be the only safety layer.

| Layer | Requirement |
|---|---|
| Hardware e-stop | Required by the charter; a **power cut**, not a software stop; **tested at rung 3** |
| Independent watchdog | Runs on the device or in a separate process. It **cuts torque** when heartbeats stop, and checks **behaviour** (commanded vs. measured), not just that the driver is alive |
| Kinematic bounds | Velocity, acceleration, torque/current and a **workspace box**, not just joint range; enforced in the channel |
| First motion | Rung-6 trials at reduced speed and torque |
| Presence | A per-session signed "human present" record before any act |
| Demonstration | `demo` disables `act()` at the broker, torque off |
| Maintain | **Observe-only** drift checks for physical targets; no scheduled motion |
| Halt | `learn-broker halt --all` (and a sentinel file) kills every driver's process group |
| Contact | No motion is classed `reversible` without a human attestation that it makes no contact |
| Tier | **Tier H** (separate OS user owning the device) is required for real hardware |

---

## 16. Placement, git, naming, promotion

### 16.1 Placement

Brains live at **`<project>/elements/domain-learned-<id>/`**, canon's
location for Elements embedded in a project (SA-015 MI-002, path per SA-019
WC-005). That makes them visible only to sessions bound to that project.
They have **no holding folder**, because a brain has no upstream until it is
promoted.

### 16.2 Git

Canon says brains embedded in a project are part of the tenant's git
history. **This tenant ignores `elements/*`** (it uses canon-author /
co-located git-per-repo; confirmed with `git check-ignore`). So `learn new`
checks the path:
- **Tracked by the tenant** (the SA-015 customer flavour): the brain is
  committed in the tenant's history.
- **Ignored by the tenant** (canon-author or co-located flavour): the broker
  runs `git init` in the brain, making it **its own local repo**. That
  matches git-per-repo and EC §1's "one Element = one repo". It is **never
  pushed** unless promoted.

### 16.3 Naming

- **Dotted name** `<publisher>.domain.learned.<id>`, where `<id>` is
  **dot-free** (`[a-z0-9]+(-[a-z0-9]+)*`) and the publisher is the owning
  tenant's first segment. **Folder:** `domain-learned-<id>`.
- **Hierarchy goes in `requires`, never in names.** Ids follow a prefix
  convention only (class `arm-so101`, instance `arm-so101-bench2`).
- **In rasa-tenant** (publisher `rasa`) the name **already validates against
  today's EC §3 regex**. Customer tenants need G2 (§19.3).

### 16.4 Class extraction and promotion

- **`extract-class`** (P3) runs once a **second** instance of the same type
  exists. Facts that hold across instances become class facts, which cite
  the instances' records as `{brain, obs, hash}`. Each instance's public
  model becomes its own facts **plus** the resolved class facts, so
  extraction is a **non-breaking** minor bump.
- **Promotion** (sharing a class brain beyond the project) is a console verb,
  never automatic (SA-019 WC-004).
  - It **strips** `observations/` and marks the brain `evidence: hash-only`.
  - It scans facts, skills and `content/` for **personal data, secrets and
    instruction-like text**.
  - It requires a human **code review** of skills, then a **publisher
    signature**.
  - It renames the brain into a publishable namespace, which goes through
    normal registry review.
- **Instance brains are never promoted.**

---

## 17. Holes found in v0.1, and how they're filled

| # | Hole | Resolution |
|---|---|---|
| H1 | No definition of "told what to learn" | Signed charter (§13) |
| H2 | "Reversible" assumed, not proven | Verified undo plus attestation; bootstrap rule (§5.4, §6.1) |
| H3 | No default for unknown controls | Fail closed (§6.1) |
| H4 | No authorization check | Charter attestation (§13) |
| H5 | Prompt injection | G-d; injection-safe context (§8.6, §12.1) |
| H6 | Skills could bypass safety | Broker sandbox (§3.3) |
| H7 | Hand-editable state | Broker single writer plus signatures (§9) |
| H8 | Learner upgrades | `migrate-brains` (§10) |
| H9 | Charter changes mid-learning | Reopen table (§13) |
| H10 | Composite tasks | §5.5 |
| H11 | Concurrent sessions | Host-global fenced leases (§12.4) |
| H12 | Runaway loops, hammering | Budgets and ceilings (§12.3) |
| H13 | Secrets and personal data | §4.1, §4.4, §8.5 |
| H14 | `.claude/skills/` writes break isolation | Broker generates them, derived from the replay (§12.1) |
| H15 | Docs trusted over reality | Ranking (§8.2) |
| H16 | When to create class brains | Second instance (§16.4) |
| H17 | Storage growth | Content store plus prune (§8.5) |
| H18 | Which rung to fall back to | `origin_rung`, per-control reopen (§11.2) |
| H19 | Teacher absent | Pause (§12.2) |
| H20 | "Up" is ambiguous | Reference frame in the charter (§15) |
| H21 | Measuring success | [`TEST_PLAN.md`](TEST_PLAN.md) scorecard |
| H22 | Tests contaminated by prior knowledge | Synthetic targets ([`TEST_PLAN.md`](TEST_PLAN.md)) |

---

## 18. Hardening review: findings and resolutions

Two independent adversarial reviewers each read v0.2 cold, with no access to
the author's reasoning. **All 30 findings are accepted.** None reopened
D1–D7.

### 18.1 Safety and security (S-01…S-15)

| ID | Sev. | Finding (short) | Resolution | Gate |
|---|---|---|---|---|
| S-01 | crit | The model could run `approve` and fake human verbs | Console-only human verbs, broker-signed (§2.1, §14.1) | P1 |
| S-02 | crit | The model could reach targets with its own tools and bypass the guard | Broker owns targets; tier S/H walls; scorers use target-side logs (§2.2, `TEST_PLAN`) | P1 |
| S-03 | crit | Unkeyed digests could be recomputed | Broker HMAC plus signed checkpoints; guard re-verifies on every act; no refresh (§9) | P1 |
| S-04 | crit | Skills had ambient authority; the static scan was decoration | Broker skill sandbox; I-22 demoted to a lint (§3.3) | P1 |
| S-05 | high | Observe and reversible were proven only within a self-chosen snapshot; first trials were unauthorized | Passive probes, the bootstrap rule, signed schema, attestation, never-reversible categories (§4.2, §5.3, §5.4) | P1 |
| S-06 | high | `bounded` downgrades, prose bounds, replayable tokens, sandbox→production swap | Typed bounds, argument-bound tokens, rendered prompts, reopen table (§6.2, §6.3, §13) | P1/P2 |
| S-07 | high | No act-time check of what a click actually hits | Identity signatures re-verified, request interception (§4.3) | P2 |
| S-08 | high | Target strings persisting into INDEX and SKILL.md | Enumerated fields, templates, approved text, I-20 (§12.1) | P2 |
| S-09 | high | Secret references could be pulled out by the target | Host-bound secret bindings, broker store, scrubbing (§4.4) | P2 |
| S-10 | high | Committed logs leak, and the chain makes the leak permanent | Base-class redaction; content store with tombstones; records gitignored (§4.1, §8.1) | P1/P2 |
| S-11 | high | SSRF, redirects, DNS rebinding, third-party load | http/browser guard rules, ephemeral profile, ceilings (§4.3, §12.3) | P2 |
| S-12 | crit | Physical safety relied on same-domain software | §15 layers; tier H required | P3/P4 |
| S-13 | high | Trust imported without re-checks (class, composite, promotion, dependency updates) | Rungs 5–6 never skipped; composite rung 5; local rung-8 re-pass; `deps.lock`; signed promotion (§5.5, §5.6, §10, §16.4) | P2/P3 |
| S-14 | med | Per-folder leases, no fencing | Host-global, fingerprint-keyed, fenced leases (§12.4) | P1 (basic) / P3 |
| S-15 | med | Path traversal, symlinks, unpinned dependencies | I-21, content-hash names, pinned hashed dependencies (§3.1) | P1 |

### 18.2 Integrity and design (D-01…D-15)

| ID | Sev. | Finding (short) | Resolution | Gate |
|---|---|---|---|---|
| D-01 | crit | The digest ledger copied from `module-tasks` re-seeds and accepts edits; the chain was unanchored; `model/` was uncovered | Checkpoints anchor the log head; everything broker-owned is covered; no refresh; signed `reconcile` (§9.1, §9.2) | P1 |
| D-02 | high | Gates without data: tokens, skill→fact links, findings, completeness, I-01 schema | `approvals.jsonl`, `skill.json`, `findings.jsonl`, enumerator-or-cosign at rung 4, I-01 = the EC §9 checklist (§5.2, §7, §14.2) | P1 |
| D-03 | high | Self-reported, gameable metrics | Structured facts, prediction records, non-null + range coverage + Wilson bound, broker-evaluated postconditions (§5.2, §8.3, §8.4) | P1 |
| D-04 | high | Exact equality deadlocks; volatile-field abuse | Comparator schema with idle-pair evidence, frozen and signed (§5.3) | P1 |
| D-05 | high | Bootstrap deadlock | `reversible-candidate` pairs, `reset()`, existence-only rung 4 (§5.4) | P1 |
| D-06 | high | Maintain would flap | Per-control windows, Wilson upper bound, targeted re-probe (§11.2) | P1 (design) / P3 |
| D-07 | high | No defined rung event set; I-02 and I-11 would misfire | Stamp events, working rung, replay (§5.1) | P1 |
| D-08 | high | Semver contradictions, caret ranges on 0.x | Surface-only versioning, no 0.x exception, explicit ranges, derived suspension (§10, §11.3) | P1 |
| D-09 | high | No crash safety or concurrent-write design | Lock, WAL, act-intent/act-result, best-effort commit (§9.3) | P1 |
| D-10 | high | Fingerprints couldn't tell units apart | `unit`/`type` strength, live check, behavioural fallback (§12.5) | P3 |
| D-11 | med | Class extraction and promotion broke the evidence model | Cross-brain citations, `hash-only`, `inherit` event (§5.6, §8.4, §16.4) | P1 (shape) / P3 |
| D-12 | med | Not agnostic for async or push targets | `snapshot(scope)`, `settle()`, `events()`, `reset()` (§4.1) | P1 (contract) / P2 |
| D-13 | high | Human verification was self-asserted | Same root as S-01: console signatures (§2.1) | P1 |
| D-14 | med | Canon-fit errors: `content/`, `$schema`, EC §1 one-repo rule, misquote, gitignored `elements/*`, I-01, capabilities | All fixed (§7, §16.2, §19) | P1 |
| D-15 | med | P1 over-built in places, under-specified where it mattered | P1 scope reset (§20) | P1 |

**Two findings of note were artifacts of timing.** The D reviewer found
`TEST_PLAN.md` and `CANON_TASK_STAGED.md` missing because it read them
before they were written. Both reviewers flagged §14 as empty, which was the
placeholder this section replaces.

---

## 19. Canon fit

Checked against canon `origin/main` `90aad42`. EC = `v1.4.0/elements/ELEMENT_CONTRACT.md`.

### 19.1 Why a brain is a `domain`

- Canon defines a domain as a "**portable foundation for a vertical**"
  (EC §2:183). v0.2 misquoted this as "a knowledge core about a subject",
  which was wrong.
- **Class brains fit the definition.** **Instance brains are deliberately not
  portable**, so G1 must say that authored domains need not be portable.
- **The case for domain still holds:**
  - a module "**extends** a tenant or a domain" (EC §2:184) and mounts into a
    parent, whereas a brain stands alone and other brains depend on it;
  - brain-to-brain `requires` is domain composition;
  - the learner itself, which does extend its tenant, is correctly a module.
- **Domain-neutrality is not canon.** It is the learner's own rule (§14.2).

### 19.2 Already fits, with no amendment

| Need | Canon basis |
|---|---|
| Embedded in the project, visible only there | SA-015 MI-002, SA-019 WC-005 |
| Brains depend on brains, with no cycles | `requires.elements`; the resolver rejects cycles (Spec §7:691) |
| Shape `learned` | `rasa{}` is free metadata (EC §6:305). **`shape_pattern` is not a canon field.** |
| Required files and fields | EC §4 (incl. `content/`, `.gitignore`), EC §5 (`$schema`, …): adopted in §7 |
| Version rules | EC §10: adopted in §10 |
| Installing the learner | The five existing policies (EC §7): files `directory-mirror`, lockfile `init-only-with-sha`, config `skip-if-exists` |
| Promotion is user-driven | SA-019 WC-004 |

### 19.3 Needs an amendment (staged as one SA, `CANON_TASK_STAGED.md`)

| Gap | Canon today | Proposed |
|---|---|---|
| **G1: authored Elements** | Not found. EC §1: "one Element = … one GitHub repo under the `RasaOS` org". SA-020 and SA-031 "scaffold a tenant-local Element" but define nothing. | Tenant-local authored Elements: runtime-authored into `<cwd>/elements/`, schema-conformant, tenant-owned, `rasa.authored_by`. They are **exempt from EC §1's org-repo rule** (a local repo or a tenant-tracked folder), **exempt from "portable"**, **data-only to the loader**, and **must declare `permissions`**. The author declares `elements:author`. |
| **G2: naming** | A publisher prefix is allowed only for `tenant` (EC §3:215-220); customer non-tenant Elements are deferred to "v2"; four-segment names already mean `<element>.<skill>` (Spec §9.4:800) | `^[a-z][a-z0-9-]*\.domain\.learned\.[a-z0-9]+(-[a-z0-9]+)*$`, with `learned` a **reserved** third segment and the id dot-free |
| **G3: registry boundary** | Registry checks assume published Elements | Never registry-resolved; leaves the project only through promotion |

### 19.4 Related canon tasks (coordinate; no dependency)

| Task | Relation |
|---|---|
| SA-020, SA-031 | They also scaffold tenant-local Elements, so G1/G2 should be written once for all three. SA-031's `{{secret:NAME}}` form is adopted here. |
| SA-024 | Brain skills may later project as Capabilities |
| SA-014 | Maintain is a local instance of drift self-heal; SH-001 is matched by layer rule 5 |
| SA-029 | A later backend for recall |
| SA-provides-collections | The learner may declare `brains` as a collection |

### 19.5 Existing canon drift found while reading (not this plan's to fix)

1. `v1.3.0/canon/STATUS.md` still says "IN PROGRESS", though v1.3.0 is LOCKED.
2. SA numbers collide: SA-024 and SA-025 mean different things in EC v1.4.0
   than in their task files; SA-035 is used twice; the highest is SA-036; and
   there is no allocation mechanism.
3. `requires.elements` is an object map in Spec §9.3:787 but an array
   everywhere in practice.
4. Spec Appendix C's name regex disagrees with EC §3.
5. SA-023 says EC §3 documents the `rasa.tenant.core` naming exception. It
   doesn't.
6. Sub-namespaced names (`rasa.domain.soccer.goalkeeping`) collide with the
   `<element>.<skill>` ID format.
7. `module-core`'s `content/SHAPE.md` is titled "Domain shape patterns".

---

## 20. Build phases

| Phase | Builds | Done when |
|---|---|---|
| **P0** | Canon task filed to `canon/tasks/triage/`; P1 entry checks (§21) pass | user approves; checks recorded |
| **P1** | Fork `module-core` → `rasa.module.learn` v0.1.0. **Core:** broker (socket, console, ledger, WAL, HMAC plus `ssh-keygen` checkpoints, basic leases), `learn` client, `check-brain` (P1 invariants), skill sandbox. **Ladder:** stamp events, per-control rungs, snapshot schema, prediction records, structured facts, citation shape reserved. **Channel:** `shell`, with its guard and copy-on-write `reset()`. **Policy:** irreversible actions always denied. Tier S. | [`TEST_PLAN.md`](TEST_PLAN.md) example 1 passes, **including its adversarial leg** |
| **P2a-core: API learner + bridge** (priority, D10) | `http` channel (§4.3 rules), broker **core/worker split** (B-08), **`api` profile** (§22.1) with the B-04 discovery rules and B-05 account identity, auth flows and secret bindings, OpenAPI reconstruction, **bridge** as a manifest-driven runtime (B-02, B-03, B-09): CLI + MCP + library, principals including `service` (B-01), personal-data detectors and `agent_output: tokenized` (B-13), typed bounds, standing approvals, the `media` profile (B-12), injection-safe generated context plus per-brain `SKILL.md`, `deps.lock`, best-effort commits. **Instance-only API brains**: class extraction stays in P3 under the build-twice rule. | examples **3** (security gate), then (D11) the **ffmpeg leg of example 6** on the `shell` channel with synthetic ground-truth fixtures, then **6** (Prism, media API), each with its bridge exam |
| **P2a-late: monitor + extras** | `monitor` profile with the B-06 automation rules and the B-07 wake launcher; local HTTP front door; webhook receiver; export (B-11). Each has its own tests. | example **7** (monitor and control) + the export and local-HTTP legs of the bridge exam |
| **P2b: web UI** | `browser` channel, act-time identity re-verification, request interception, personal-data redaction | example 2 |
| **P3** | `serial` channel plus simulator; §15 layers in simulation; fingerprint strength; `extract-class` and inheritance; maintain windows; **composites**; tier H recommended | examples 4 (incl. the transfer leg), then **8** (build: composite) |
| **P4** | The user's machine, **tier H required**; `camera`; hardware e-stop | example 5 |
| **P5** | v1.0.0, **redesigned from the real brains** produced in P1–P4 (the `module-tasks` lesson); canon SA locks | `check-brain --all` clean everywhere |

**Deferred from P1** (D-15):
- composites;
- `extract-class` and inheritance;
- promotion;
- per-brain `SKILL.md`;
- standing approvals;
- personal-data redaction (secret scrubbing stays in P1);
- demonstration mode;
- `migrate-brains`;
- auto-commit;
- lease-break by signed verb (P1 breaks leases only on holder death).

**Built in from day one**, because retrofitting them would mean migrating
every P1 brain:
- the broker and console;
- signatures;
- stamp events;
- per-control rungs;
- the citation shape;
- the snapshot schema;
- prediction records;
- the WAL.

---

## 21. P1 entry checks

Run these before any P1 code. Record the results in the learner's
`CHANGELOG`.

1. **The Claude Code tier-S controls work on the installed version.**
   Confirm each §2.2 setting key, and that **denyRead actually blocks**
   reading the broker's state directory from both Bash **and** the Read tool.
   Also confirm that a `WebFetch` deny or hook can block charter hosts (the
   docs didn't confirm hook matching for WebFetch).
2. **`ssh-keygen -Y sign/verify`** is available on the target OS.
3. **The skill sandbox mechanism** (bubblewrap on Linux / sandbox-exec on
   macOS) is available where P1 runs.
4. **Git behaviour for this tenant.** `elements/*` is ignored, so brains are
   their own local repos (§16.2). **Confirmed by the user on 2026-11-15
   (D9).**
5. **The schema regex** accepts `rasa.domain.learned.<id>` (EC §3 says yes;
   check `RasaOS/schema`'s actual validator).

---

## 22. Learning profiles

A **profile** is the knowledge the learner has about a **medium**: a
protocol, a file type or a kind of interface. It is never knowledge about a
subject or a particular target. Profiles ship inside the learner (it is
still one module, D1), alongside the channels. A profile contributes:

- the passive probe catalogue for its channel (§4.2);
- extra fact **relations** (extending the closed set in §8.4);
- extra snapshot **comparators** (§5.3);
- **codegen templates** for the bridge (§23);
- doctrine: how to climb the ladder for this medium.

The learner's domain-neutrality scan still applies. Protocol knowledge (HTTP,
OAuth, EBU R128 loudness) is allowed; subject knowledge (law, medicine, any
named product) is not.

| Profile | Channel(s) | Phase |
|---|---|---|
| `cli` | shell | P1 |
| **`api`** | http | **P2a (priority)** |
| `media` | any channel that produces media files | P2a |
| `monitor` | any | P2a |
| `web-ui` | browser | P2b |
| `device` | serial, camera | P3 |

### 22.1 The `api` profile: learning an HTTP API end to end

The goal: point the learner at an API and end up with a brain that knows
**everything it safely can** about that API:
- what it needs (credentials, headers, versions);
- what it offers (endpoints, operations, resources, workflows);
- exactly how requests and responses are shaped;
- how it behaves: pagination, rate limits, async jobs, errors, idempotency,
  caching;
- which operations are safe.

**Each API gets its own brain.** The class/instance split fits APIs exactly:

| Brain | Holds | Example |
|---|---|---|
| **class** | the API product and version: operations, schemas, behaviours | `rasa.domain.learned.orbit-v2` |
| **instance** | **your** account on it: credential binding, quotas, account-specific facts | `rasa.domain.learned.orbit-v2-acme` |

Two accounts on the same API share the class, and learn only their deltas
(§5.6). **P2a builds instance brains only.** The class is extracted in P3,
once a second account exists (build twice, then abstract).

**The ladder, as the API profile runs it:**

| Rung | What the API profile does |
|---|---|
| 1 Locate | Base URL reachable; TLS and server headers recorded |
| 2 Identify | **Discovery under the §4.2 rule (corrected by B-04): rungs 1–4 send only `GET` to charter-listed paths.** Sources, in order: (1) charter-provided docs and specs; (2) the fixed well-known list (`/openapi.json`, `/openapi.yaml`, `/swagger.json`, `/v3/api-docs`, `/.well-known/api-catalog`, `/.well-known/openid-configuration`, `/.well-known/oauth-authorization-server`), **only if the charter opts in**; `HEAD`/`OPTIONS` only per path where the charter opts in; GraphQL introspection only for a charter-listed endpoint; (3) **target-supplied URLs** (`Link`, `_links`, `next`, `Location`) are **recorded as existence evidence and not fetched** until they match a charter path pattern; (4) error text from those `GET`s. **Method probing to read `Allow` is an act** (rung 6, sandbox). **Path guessing** with wordlists is never passive: allowed only in a declared sandbox, within budget, on a target the charter says you own, and never against third-party production. |
| 2–3 Auth | **Detect the scheme from unauthenticated responses and docs only**: 401 + `WWW-Authenticate`, spec `securitySchemes`, error text, OAuth/OIDC metadata. **A login or token request is a console-approved act** with a failure budget of 1, so it can never lock an account or trigger a flood of sign-in emails (B-04). **The human puts the credential into the broker's store at the console** and binds it to host, header, **account fingerprint and `env`** (B-05). **The model never sees a value.** **OAuth** (B-05): every endpoint must be on a charter-listed host and match the charter's issuer (`iss` check, RFC 9207); PKCE S256 + `state`; a one-shot listener on `127.0.0.1` with a random port and a short lifetime; scopes come from the charter and are shown at the console **with the authorization host** before the browser opens; `prompt=select_account`; dynamic client registration is an act. The brain learns token lifetime, refresh, and the **scope → operation** map. |
| 3 Connect, identity | **The account is the unit** (B-05). Its fingerprint is: origin + account id (from a charter-listed whoami operation, OIDC `sub`, or token introspection) + an environment marker. It is recorded at binding, compared with the console-signed `env: sandbox\|production`, and **re-verified at connect and before every non-observe act**. A mismatch refuses the act and reopens the brain. **Rung 6 requires `env: sandbox`.** |
| 3 Connect | Authenticated read session stable. **State probes** (charter-listed list/read operations) form the snapshot. Volatile response parts (`Date`, request ids, rotating ETags) are justified by idle pairs. |
| 4 Map | Operation inventory as `(method, path template)` pairs, from specs, links, and **template inference** (clustering observed URLs: `/contacts/123` → `/contacts/{id}`). Coverage is measured against any published spec. |
| 5 Classify | The HTTP method is only a **prior**; the class is set by evidence (§6). Never-reversible categories apply: anything that sends messages, charges money, publishes, or registers a webhook to an external URL. |
| 6 Probe | In the sandbox, or after `reset()`: create→delete pairs; **required-field discovery** by leaving out one field at a time; type, constraint and enum discovery from 400/422 messages |
| 7 Model | Predictions of response schemas and state effects: `POST /contacts` makes the list count go up by 1, and the returned id appears in `GET` |
| 8 Skills | Workflows composed from operations (e.g. "sync contacts"); plus the **bridge** is generated (§23) |

**API fact relations** (added to the closed set in §8.4):

| Relation | Captures |
|---|---|
| `schema-request`, `schema-response` | JSON Schema inferred from ≥n samples: types, formats (date-time, uuid, email), nullability, enums (only when low-cardinality **and** stable), how often each field is present |
| `auth` | scheme, header or field, token lifetime, refresh flow, scopes per operation |
| `pagination` | style (offset / page / cursor / Link), parameters, how it ends |
| `rate-limit` | headers, observed limits, `Retry-After` behaviour |
| `idempotency` | key header; whether retries are safe |
| `caching` | ETag / `If-None-Match` / `Last-Modified` behaviour |
| `error-shape` | the error body format (e.g. `application/problem+json`), status → meaning |
| `async` | `202` + `Location` or status polling, completion signal, webhook callbacks, settle latency |
| `link` | a field output by operation A is an input to operation B. These links form the **capability graph**. |
| `version` | how the version is selected (path, header, media type) and the deprecation signals seen |

**Derived views.** These are generated deterministically from **confirmed**
facts. The model never writes them, and they never hold hypotheses.

| File | What it is |
|---|---|
| `content/model/openapi.json` | **OpenAPI 3.1**, reconstructed. Each operation carries `x-rasa-class`, `x-rasa-rung`, `x-rasa-confidence` and `x-rasa-evidence` (citation ids). Because it is a standard format, other tooling can use it too. |
| `content/model/asyncapi.json` | event surfaces (SSE, websocket, webhooks); later in P2a |
| `content/model/capabilities.md` | the **functionality map**: resources, operations and workflows, generated from the capability graph |

**Protocol coverage:**

| Protocol | Support | When |
|---|---|---|
| REST/JSON | full | P2a |
| GraphQL | introspection → schema; queries and mutations classified **by evidence** (queries can mutate) | P2a |
| JSON-RPC | supported | P2a |
| SSE and websocket | through `events()` | P2a |
| Webhooks | a broker-hosted local receiver; a public tunnel only if the charter allows it | P2a |
| gRPC | server reflection | later |
| MQTT, Modbus, BLE | future channels, not HTTP | later |

### 22.2 The `media` profile: image, audio and video editing

Media editing is a good thing to learn **safely**. All work happens on
**copies** in the copy-on-write sandbox, so almost everything is reversible.
The irreversible acts are few and obvious: overwriting originals,
publishing, and uploading to anything external.

The hard part is **measuring the effect**. The profile adds probes and
comparators:

| Medium | Probes | Comparators |
|---|---|---|
| all | container, codec, duration, frame rate, resolution, sample rate, channels | `duration±tol`, `dims=`, `codec=` |
| image | perceptual hash, SSIM/PSNR against a reference, histogram | `phash≤d`, `ssim≥s`, `hist-delta≤` |
| audio | integrated loudness (EBU R128 LUFS), true peak, spectrum centroid, silence spans | `lufs±tol`, `peak≤`, `silence-at` |
| video | scene-cut times, per-scene hashes, frame count, audio/video sync offset | `cuts±tol`, `sync≤` |

**Rules:**
- **The instrument must be independent of the target.** When learning a
  media tool, effects are measured with a **different** library. Otherwise
  the target grades itself.
- **Subjective quality is not evidence.** "Looks good" or "sounds clean" from
  the model's vision or hearing is rank 4. A finish line must be a **metric**,
  or a **signed human judgement** at the console.
- **Targets can be any channel:** CLI tools (shell), media APIs (http), and
  desktop editors (desktop, P5+).
- **(B-12) Independence at the decoder level.**
  - "A different library" isn't enough: ffmpeg and PyAV share libavcodec;
    Pillow and ImageMagick share libjpeg/libpng.
  - Record each instrument's decode library and version, and refuse if it
    matches the target's. Otherwise require **two instruments that agree**.
  - Instruments are pinned, hashed, and run in **workers** (B-08), because
    decoders parse hostile files.
- **(B-12) Fidelity against metric gaming.**
  - Every media postcondition pairs its metric with a **fidelity check
    against the source** (SSIM, perceptual hash or spectral correlation
    after the declared transform).
  - Degenerate-output detectors catch silence, constant frames and noise.
  - The rung-9 human check uses **held-out** inputs.
- **(B-12) Disk.**
  - A size-capped sandbox volume, with reflink-or-refuse.
  - **Downscaled proxy clips** for rungs 6–7.
  - A free-space check before each trial.
  - Broker state on a separate volume, or with reserved space.
- **(B-12) Originals are protected by typed bounds.**
  - `path_under(out)` and `path_not_under(originals)` (§6.2).
  - Originals mounted read-only in production.
  - "Output equals input" is its own **irreversible** variant of a control.

### 22.3 The `monitor` profile: watching and controlling things

| Piece | What it is | Who runs it |
|---|---|---|
| **Watch** | a scheduled `observe`-class probe (interval or cron). Results go to a **separate, gitignored operational store** with retention, size caps and redaction, **not** the evidence chain. Only alert firings, automation fires and drift outcomes enter the chain (B-13). | the broker, with **no AI** |
| **Alert** | a rule over observed fields: threshold, rate of change, absence (a heartbeat missed). It notifies the human at the console and can request an **AI wake** (below) | the broker |
| **Automation** | condition → action rules, constrained by the rules below. **Never irreversible.** | the broker, as principal `automation` (§23.4) |

**Authority (B-07).** Watches, alerts, wake targets and automations are all
**console-signed and expiring**. An agent may only **propose** them.

**Automation rules (B-06):**

| Rule | Detail |
|---|---|
| Actions | **Absolute, idempotent set-points only**, or actions guarded by a `state_in` envelope checked on a fresh observation before each fire. No relative steps (`+1`, `+5°`). |
| Firing | Edge-triggered, with **hysteresis**, a **minimum dwell** and a **cooldown**, so nothing chatters at a threshold |
| Conflicts | Two enabled rules on the same actuator with overlapping conditions are **refused at signing**, unless a priority is signed with them |
| Races | A manual operator act puts a **manual hold** on rules for that actuator. Lease priority: halt > operator > automation acting in the safety direction > agent > other automations. Agents have a maximum lease-hold time. |
| Inputs | Only **broker-pulled observations, within a maximum age**. Pushed events (SSE, webhooks) may raise alerts but **never actuate**. |
| Pools | Rates and budgets are pooled per **(unit fingerprint, action)** across **all** principals, rules and watches, in the host-global store. Ten small rules can't add up to ten times the rate. |
| Lifecycle | Rules expire and are re-confirmed at rung 9. They are **suspended (derived)** when any control they use is reopened or suspended, or when the charter is amended. |
| Kill switch | An agent **may trip** it; only the console re-arms it |
| Physical targets | **No automations** until P4, and then only with tier H, a device-side interlock, and an explicit §15 amendment |

**AI wake (B-07):**
- **The broker never starts a model.** It sends a wake request to a small
  **launcher** running as the model's OS user. The launcher starts Claude
  Code under the managed tier-S settings with a scrubbed environment, no
  inherited file descriptors, and a short-lived agent credential scoped to
  that alert.
- **The wake payload is enumerated fields only** (§12.1): ids, numbers,
  thresholds, timestamps. It never contains target strings.
- **Limits:** a per-rule cooldown, a global cap on wakes per day, and at most
  one drift wake per control per window.
- **A woken session has the agent ceiling only.** It runs no unattended
  rung-6 probes outside a declared sandbox with `reset()`.

Scheduling uses the broker's own scheduler. Coordinate with
`rasa.module.jobs` (scheduled jobs) and canon SA-024's proposed
"automation" Capability rather than inventing a third scheduler.

---

## 23. The bridge: AI-free access to everything learned

**Purpose:** once something is learned, operating it shouldn't need an AI.
Every graduated brain exposes what it learned as **deterministic
operations**, which a **human operator**, **any AI**, or an **automation**
can call, separately or together. **"No AI in the request loop" does not mean
"no guard in the loop".** The broker is deterministic code. Bridge calls go
through the same guard, leases, journal and approvals as everything else.
That is what makes it safe for a human and an AI to share one target.

### 23.1 Shape

One gateway, served by the broker, covers **every** brain under one namespace,
`<brain-id>.<operation|skill|watch>`. It has several front doors, all thin:

| Front door | For | Form |
|---|---|---|
| **CLI** | humans, shell scripts, cron | `rasa-bridge orbit-acme contacts.list --since 2026-11-01` |
| **MCP server** | any AI agent (Claude or others) | one tool per operation, `orbit_acme__contacts_list`, with a generated JSON-schema input |
| **Library** | apps and scripts | the learner's fixed `client.py` (stdlib), reading the brain's manifest and calling the gateway (§23.2) |
| **Local HTTP** | dashboards and local apps | `unix:` socket by default; `127.0.0.1` only when enabled (protections in §23.6) |

**What is exposed (corrected by B-09):**
- **An operation is exposed only when** its control is at rung ≥7, it has a
  class, **and the human has approved it at rung 9**. That approval covers
  the list of exposed operations plus the principal ceilings, and its
  manifest digest is stamped like SKILL.md.
- Skills that passed rung 8, and approved watches.
- Irreversible operations only as **"approval-required" stubs** (§23.4).

**Exposure is computed per call** by the core from the stamp replay: the
control's rung, class and suspension, the state of its dependencies, and the
charter version. The manifest is only a cache, and the MCP front door sends
`tools/list_changed` on every stamp event. **The gateway enforces
everything.** Front doors are untrusted conveniences, and `bridge.lock` is
hygiene only (B-09).

**What is never exposed:** hypotheses, unverified controls, or anything
suspended or reopened.

### 23.2 A fixed runtime reading a data manifest (redesigned by B-02)

v0.4 generated per-brain Python from learned facts. **The target controls
those strings** (field names, parameter names, path templates, enum values,
error text), so a hostile field name could become code in the operator's
process. v0.5 removes that:

- **No per-brain executable code.** The CLI, the MCP shim, local HTTP and
  `client.py` are **fixed learner-release code** that interpret
  `content/bridge/manifest.json` (**data**) at runtime. If typed stubs are
  ever wanted, their identifiers are broker-minted and their literals are
  emitted only through `json.dumps`.
- **One identifier rule.** Every caller-facing identifier (tool name, flag,
  kwarg, property name, enum value) must match `^[a-z][a-z0-9_]{0,47}$` and
  must not be a keyword or dunder.
  - Anything else gets a **minted** name (`field_07`), and the wire name is
    kept in a data table.
  - Enums that fail the rule are dropped: the field stays a string,
    validated in the gateway.
  - A **collision after normalization** (`contacts.list` vs
    `contacts_list`, or truncation) **fails generation**.
- **No target text in caller-facing schemas.** No target-derived
  `description`, `title`, `examples`, `default` or `pattern`. §12.1/I-20 now
  also cover `openapi.json` and `capabilities.md`, which are AI context and
  inputs to other people's codegen.
- **Code the model wrote** exists only as **skills**, which run sandboxed.
- **The manifest** lists every operation: argument schema, class, required
  principal, rate limits, signature digest. It is re-rendered on every stamp
  event, and **I-26** checks that it re-renders byte-identically and that
  every identifier conforms.

### 23.2b Classify what goes on the wire, not the name (B-03)

The guard used to check the operation the **caller named**. An agent could
smuggle a different request through a permitted name. Now:

- **The core renders the wire request** from a per-operation template:
  - path parameters are percent-encoded to the RFC 3986 unreserved set
    (no `/ ? # %` and no `..`);
  - query and body keys are limited to the **learned set**
    (`additionalProperties: false`);
  - header arguments reject CR, LF and NUL;
  - caller-supplied `Authorization`, `Cookie`, `Host`,
    `X-HTTP-Method-Override`, `X-Forwarded-*` and hop-by-hop headers are
    **refused**.
- **The guard re-classifies the rendered request.** The method, the path
  matched to **exactly one** template, and the key sets must equal the
  operation's signature. A parameter that selects a separately learned
  variant (`?hard=true`) is never a free argument anywhere else.
- **Follow-ups** (pagination `next`, async `Location`, redirects) must match
  the operation's **learned** pagination or status template. Page and poll
  counts are capped.
- **GraphQL:** the bridge exposes only **persisted documents** learned at
  rungs 6–7, and callers pass variables only. Any GraphQL body is parsed,
  only one operation is allowed, and its class is the maximum over all root
  fields, with aliases resolved.
- **JSON-RPC** batches are classified element by element, or refused.

**What "no AI" means in practice:** the learned behaviour is compiled into
the bridge, so a call just works:
- auth (token refresh);
- pagination;
- retries with idempotency keys;
- backoff on rate limits;
- async job polling and settle;
- error mapping;
- validating input against the learned schema **before** sending anything.

### 23.3 Drift at runtime

- **Every bridge call is checked against the model.** That covers the
  response schema, the expected status and the expected effect.
  - **Compatible mode** (B-10): additive optional fields only open a finding.
    Removed or retyped fields return `drift_suspected`.
  - **Effect checks** run only for mutating operations, using the cheapest
    predicted probe (e.g. GET the returned id), sampled above a call rate.
    A `shared_target` charter switches them to consistency checks.
  - **Drift findings are de-duplicated per control.**
- **A mismatch never passes garbage through.** It returns a typed
  `drift_suspected` error, opens a finding, and counts toward that control's
  maintain window (§11.2).
- **Retries (B-10).** Only for `observe` operations, or where de-duplication
  by idempotency key was **verified at rung 6** (the same key sent twice in
  the sandbox produced one effect). Otherwise the result is
  `outcome_unknown`. Every attempt counts against `rate`, and a retry shares
  one token use only under a verified key.
- **Pagination** has page and item caps, plus cursor-cycle detection.
- **Relearning is AI work.** The broker can wake an AI session to relearn the
  affected control, after which the bridge is regenerated.
- **Operators see this as a clear error**, not a silent change in behaviour.

### 23.4 Principals: humans and AIs, separately or together

| Principal | Authenticates with | Ceiling | Irreversible operations |
|---|---|---|---|
| **operator** (a human **at a TTY**, nothing else) | a **short-lived, console-issued** credential in a `denyRead` directory or the OS keychain. **Never** in argv, env, shell history or project files; the CLI refuses `--token` and environment credentials (B-01) | the charter's operator ceiling | confirmed in the operator's own terminal: the broker renders the prompt from canonical arguments, and the operator **types back a broker-shown nonce**. Refused when stdin isn't a TTY. There is **no `--yes`**. |
| **agent** (an AI) | a credential delivered by a **one-time pairing code typed at the console**, bound to the session id, never stored in config (B-01) | the charter's AI ceiling (≤ the operator's) | a per-action token from the console, as in §6.3 |
| **service** (cron, scripts, apps, dashboards) (B-01) | a console-signed service credential, scoped to a **named operation list** | ≤ an automation's | **never** |
| **automation** | its signed rule id | only the actions in that rule's approved predicates | **never** |

**Which AI clients may be agents (B-01).**
- **In tier S:** only Claude Code with the §2.2 controls verified **when the
  credential is issued**, and with **no file- or exec-capable MCP server or
  hook enabled**. (Those run outside the sandbox and could read the operator
  credential.)
- **Any other AI client requires tier H.** The charter field `agent_clients`
  lists the allowed ones.
- **Registration.** The bridge's MCP server is registered in **user or
  managed** scope only, at an absolute learner path. `.mcp.json`,
  `.claude/settings*.json` and `~/.claude.json` are under `denyWrite` plus an
  Edit deny, so the model can't redirect the server's command.

**What an agent receives (B-13).** `agent_output` in the charter decides
what an agent sees in operation results:
- `redacted`
- **`tokenized` (default):** stable placeholders that the gateway turns back
  into real values only inside operator-side outputs or sandboxed skills.
  The agent can **move data it can't read**.
- `raw`

Personal-data detectors ship in P2a.

**Working together:**
- **Shared state and leases.** All principals act through the same
  fingerprint-keyed, fenced leases (§12.4), so a human and an AI can't
  issue conflicting commands to the same target.
  - **The operator can pre-empt.** The fencing epoch moves on, so the
    agent's next act is refused cleanly.
- **Handoff.** An agent can `propose` an action. It appears in the operator's
  queue, and the operator's approval executes it as
  **`operator{on_behalf_of: <agent session>}`**, with both ids in the
  `act-intent`, so the originator is never lost (B-01).
  - The prompt is rendered from canonical arguments only.
  - Anything above the agent's ceiling is approved as an argument-bound,
    single-use token.
  - Proposals are rate-limited per agent session.
- **One journal.** Every call records principal, front door, operation,
  arguments hash and result, so "who did what" is always answerable.
- **Same ceilings for every principal**, including rate ceilings and budgets.

### 23.5 Export: leaving the guard on purpose

`export` is a **console verb only**. It produces standalone artifacts that
run **without** the broker, for embedding in your own apps: the OpenAPI
document, a client SDK and a CLI.

- Every file is stamped **UNGUARDED** at the top.
- By default it includes only confirmed `observe`/`reversible`/`bounded`
  operations. Irreversible operations are included only when the human names
  them explicitly.
- Secrets are never embedded. Credentials come from the environment of
  whoever runs the **exported code**, through a **separately bound export
  credential**, so the target can tell guarded traffic from unguarded and
  you can revoke them separately (B-11).
- **(B-11) The exported client keeps host binding.** It pins the origin,
  requires TLS, sends credentials only to that exact origin, and **never
  follows** a cross-origin redirect, `next` or `Location`.
- **(B-11) Allowlisted export view:**
  - no evidence ids;
  - `servers` replaced with placeholders unless the human names them;
  - path-guessed operations excluded by default;
  - no enums or examples taken from observed values;
  - a personal-data scan for **class brains too**, not just instance brains;
  - B-02's identifier rules apply.
- **Instance brains** (account-specific data) export only after a personal
  data scan and a human confirmation.
- Output goes to a console-chosen path **outside the project**, and every
  export is recorded in the ledger with file digests.

### 23.6 Bridge hardening (author's pass; the independent review is in §24)

| Risk | Control |
|---|---|
| A local web page calls the `127.0.0.1` bridge (CSRF, DNS rebinding) | Unix socket by default. When HTTP is enabled: credentials in a header only (never a cookie), a `Host` check, `Origin` rejected unless allowlisted, no CORS |
| MCP tool descriptions inject future AI contexts | descriptions rendered from enumerated fields only (§12.1, S-08) |
| The agent obtains the operator credential | tier-S `denyRead` + Read deny on the operator credential path; tier H for hardware and real accounts |
| An automation escalates | signed by a human; typed predicates only; never irreversible; kill switch; rate ceilings |
| A stale bridge acts on a changed target | response validation → `drift_suspected`; per-control suspension |
| Bridge code compromised | no per-brain code (§23.2); fixed learner runtime + data manifest; the gateway enforces regardless of the front door |
| Export leaks capability | console-only, stamped UNGUARDED, irreversible excluded by default, ledger record |

### 23.7 Phase

The bridge ships across P2a:
- **P2a-core:** CLI, MCP and library.
- **P2a-late:** local HTTP, the webhook receiver and export, each with its
  own tests (§20).

Every example from 3 onwards ends with a **bridge exam** (TEST_PLAN).

---

## 24. Bridge and API-learner review: findings and resolutions

A third independent adversarial reviewer read §22–§23 cold. It raised **13
findings, all accepted**; none reopened D1–D10. One finding, that TEST_PLAN
lacked examples 6–8, was an artifact of timing: they were added while the
review ran.

| ID | Sev. | Finding (short) | Resolution | Gate |
|---|---|---|---|---|
| B-01 | crit | Tier S keeps principals apart only inside Claude Code's sandbox; other AIs, MCP servers and cron sit outside it. Handoff launders authority. | Operator = a human at a TTY, with a credential never in argv, env or files; console pairing for agents; a `service` principal; `agent_clients` (non-Claude clients need tier H); MCP registered in user/managed scope, config files write-denied; `on_behalf_of` handoff (§23.4) | P2a-core |
| B-02 | crit | Codegen from target-controlled strings could inject code and schemas | **No per-brain code**: a fixed runtime plus a data manifest; the identifier rule with minted names; no target text in caller-facing schemas; I-26 (§23.2) | P2a-core |
| B-03 | high | The guard classified the name, not the wire request (path smuggling, method override, caller auth, GraphQL aliasing, target-steered follow-ups) | The core renders and re-classifies the wire request; header denylist; follow-up templates; persisted GraphQL documents (§23.2b) | P2a-core |
| B-04 | high | "Passive" discovery wasn't passive; auth discovery could lock accounts or send emails | GET to charter paths only; target URLs recorded, not fetched; method probing is an act; login is an approved act with a failure budget of 1 (§22.1) | P2a-core |
| B-05 | high | For APIs the sandbox is the account; OAuth endpoints came from the target | Account fingerprint + `env`, re-verified before non-observe acts; rung 6 requires sandbox; OAuth hardening (`iss`, PKCE, charter hosts and scopes, `select_account`) (§22.1, §6.2) | P2a-core |
| B-06 | high | Automations were bounded per act, not over time; they chattered, conflicted, raced, and contradicted §15 | Absolute set-points or a `state_in` envelope; edge triggers with hysteresis, dwell and cooldown; conflicts refused at signing; manual hold; lease priority; pulled inputs only; pooled rates; no physical automations before P4 (§22.3) | P2a-late |
| B-07 | high | AI wake had no authority model and could leak keys or carry injections | Everything console-signed; a launcher under the model's user (the broker never spawns a model); enumerated payloads; wake caps (§22.3) | P2a-late |
| B-08 | high | Parsers of hostile input ran inside the key-holding broker | Core/worker split; workers run sandboxed with no keys and one `execute` call; the tunnel reaches only the receiver worker; safe YAML in a worker; no target-derived regexes in the core (§3.1) | P2a-core |
| B-09 | high | Exposure was fixed at generation, tied to the wrong trigger, and began before graduation | Per-call exposure from the replay; rung-9 approval of exposed operations; the gateway enforces; signature changes are major (§23.1, §10) | P2a-core |
| B-10 | med | Retries double effects; endless pagination; false drift; traffic multiplication | Retries only on observe or a verified idempotency key; caps and cycle detection; compatible-mode response checks; sampled effect checks; `shared_target` (§23.3) | P2a-core |
| B-11 | med | Export dropped host binding and leaked internals | Origin pinning; no cross-origin follows; allowlisted export view; separate export credential; output outside the project (§23.5) | P2a-late |
| B-12 | med | Media instruments shared decoders; metrics could be gamed; disk exhaustion; originals not protected | Independence at the decoder level or two agreeing instruments; fidelity checks and degenerate-output detectors; proxy clips and disk caps; `path_under` / `path_not_under` (§22.2, §6.2) | P2a-core |
| B-13 | high | Spec gaps: personal data vs agent outputs; missing charter fields; class/instance phase; unbounded storage | Detectors in P2a + `agent_output: tokenized`; new charter sections and amendment rows; instance-only API brains in P2a; a separate operational store (§13, §20, §22.1, §22.3, §23.4) | P2a-core |

**New invariant.**

| # | Invariant | Phase |
|---|---|---|
| I-26 | Bridge manifests re-render byte-identically from stamp replay plus templates; every caller-facing identifier matches the identifier rule; no target-derived text in caller-facing schemas | P2a |

**New P2a entry checks** (these extend the §21 list):

6. From inside the Claude Code sandbox, `/proc/*/environ`, `/proc/*/cmdline`
   and shell history files are **unreadable** (B-01).
7. The bridge's MCP server is registered in user or managed scope, and
   `.mcp.json` / settings files are write-denied (B-01).
8. Workers run in the sandbox with no access to the core's key directory
   (B-08).
