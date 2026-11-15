"""Skill template: copy this folder into .claude/learn/drafts/<name>/ and edit.

Only ctx.act("<literal control id>", **args) and ctx.snapshot() reach the
world. Allowed imports: json, math, re, time, datetime, itertools, functools,
collections, statistics, string, decimal, fractions.
"""


def run(ctx, **args):
    snap = ctx.snapshot()
    # decide from the snapshot, then act through declared controls only
    # ctx.act("vault.add", bin="A", item="widget", qty=1)
    return {"seen_fields": len(snap)}
