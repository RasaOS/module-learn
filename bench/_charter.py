"""Shared by the bench setup scripts: render a charter draft from the project's template."""

import json
import os


def write_draft(project, brain, machine, prose):
    tpl_path = os.path.join(project, ".claude", "learn", "templates", "charter.md")
    with open(tpl_path, "r", encoding="utf-8") as f:
        tpl = f.read()
    text = tpl.replace("{{BRAIN}}", brain).replace("{{CHARTER_JSON}}", json.dumps(machine, indent=2))
    for heading, body in prose.items():
        text = text.replace("## %s\n\n" % heading, "## %s\n\n%s\n\n" % (heading, body), 1)
    drafts = os.path.join(project, ".claude", "learn", "drafts")
    os.makedirs(drafts, exist_ok=True)
    path = os.path.join(drafts, "%s.charter.md" % brain)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path
