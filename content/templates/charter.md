# Charter — {{BRAIN}}

This charter turns "learn to operate X" into a contract. The human reads it at
the broker console and signs it there (rung 0). Prose is for people; the
broker reads only the JSON block below.

## Target

What it is and where it lives.

## Goal

The task, in one sentence.

## Finish line

Measurable: e.g. "manifest matched in 5/5 runs from random starts".

## Authorization

I own, or am authorized to operate, this target. Basis: ...

## Machine charter

Fill in every empty field. `channels.shell.target` must be an absolute path.
Never put secret values here; bind them at the broker console
(`secret set NAME host`) and reference them by NAME.

```json
{{CHARTER_JSON}}
```
