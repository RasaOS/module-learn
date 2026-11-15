"""The shell channel (P1): learn and operate a command-line tool.

- The target runs in a per-brain **copy-on-write sandbox** directory under the
  broker's state dir; `reset()` restores it from the charter's seed (or empty).
- Arguments are rendered into an argv array from the control's template; there
  is never a shell, so no interpolation.
- The environment is scrubbed; only charter-declared, non-secret variables and
  `RASA_LEARN_NONCE` are passed.
- Network isolation and hiding the broker's key dir use bubblewrap (Linux) or
  sandbox-exec (macOS) when present; otherwise results carry
  `isolation: none` and the README says so.
- Snapshots are channel-level: a file-tree walk of the sandbox (JSON files are
  flattened into fields), never a call to the target.
"""

import json
import os
import re
import shutil
import subprocess
import sys

from ..snapshot import flatten
from ..util import LearnError, file_digest
from .base import MAX_TEXT, check_args, scrub

PASSIVE_TOKEN = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
DEFAULT_PASSIVE = [["--help"], ["--version"], ["help"], ["help", "*"]]


class ShellChannel:
    name = "shell"

    def __init__(self, cfg, ctx):
        self.ctx = ctx
        target = cfg.get("target")
        if not target or not os.path.isabs(target):
            raise LearnError("bad_charter", "shell.target must be an absolute path")
        self.target = target
        self.env_extra = {str(k): str(v) for k, v in (cfg.get("env") or {}).items()}
        for k in self.env_extra:
            if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", k):
                raise LearnError("bad_charter", "bad env var name: " + k)
        self.seed_dir = cfg.get("seed_dir")
        self.production_dir = cfg.get("production_dir")
        self.passive = cfg.get("passive") or DEFAULT_PASSIVE
        self.timeout = float(cfg.get("timeout_s", 10))
        self.sandbox_dir = os.path.join(ctx.state_dir, "sandboxes", ctx.brain_id, "shell")

    # ---- lifecycle -------------------------------------------------------
    def restorable(self, where):
        return where == "sandbox"

    def locate(self):
        ok = os.path.isfile(self.target) and os.access(self.target, os.X_OK)
        return {"ok": ok, "target_exists": os.path.isfile(self.target), "executable": ok}

    def fingerprint(self):
        if not os.path.isfile(self.target):
            raise LearnError("not_found", "target not found")
        return [{"field": "binary_sha256", "value": file_digest(self.target), "strength": "unit"},
                {"field": "binary_name", "value": os.path.basename(self.target), "strength": "type"}]

    def live_unit(self):
        return {"binary_sha256": file_digest(self.target)} if os.path.isfile(self.target) else {}

    def reset(self):
        if os.path.exists(self.sandbox_dir):
            shutil.rmtree(self.sandbox_dir)
        if self.seed_dir:
            if not os.path.isdir(self.seed_dir):
                raise LearnError("bad_charter", "shell.seed_dir does not exist")
            shutil.copytree(self.seed_dir, self.sandbox_dir, symlinks=False)
        else:
            os.makedirs(self.sandbox_dir)
        return {"ok": True}

    def _ensure_sandbox(self):
        if not os.path.isdir(self.sandbox_dir):
            self.reset()

    def _cwd(self, where):
        if where == "sandbox":
            self._ensure_sandbox()
            return self.sandbox_dir
        if where == "production":
            if not self.production_dir or not os.path.isdir(self.production_dir):
                raise LearnError("no_production", "the charter declares no shell.production_dir")
            return self.production_dir
        raise LearnError("bad_where", "where must be sandbox or production")

    # ---- execution -------------------------------------------------------
    def _wrap(self, argv):
        iso = self.ctx.isolation
        if iso == "bwrap":
            return ["bwrap", "--dev-bind", "/", "/", "--tmpfs", self.ctx.keys_dir,
                    "--unshare-net", "--die-with-parent", "--"] + argv, "bwrap"
        if iso == "sandbox-exec":
            profile = ('(version 1)(allow default)(deny network*)'
                       '(deny file-read* (subpath "%s"))' % self.ctx.keys_dir)
            return ["sandbox-exec", "-p", profile] + argv, "sandbox-exec"
        return argv, "none"

    def _run(self, tail, where, nonce):
        cwd = self._cwd(where)
        env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": cwd,
               "RASA_LEARN_NONCE": nonce}
        env.update(self.env_extra)
        argv, iso = self._wrap([self.target] + list(tail))
        try:
            proc = subprocess.run(argv, cwd=cwd, env=env, capture_output=True,
                                  timeout=self.timeout, stdin=subprocess.DEVNULL)
            out = proc.stdout.decode("utf-8", "replace")[:MAX_TEXT]
            err = proc.stderr.decode("utf-8", "replace")[:MAX_TEXT]
            res = {"exit": proc.returncode, "stdout": out, "stderr": err, "isolation": iso}
        except subprocess.TimeoutExpired:
            res = {"exit": None, "timeout": True, "stdout": "", "stderr": "", "isolation": iso}
        res["argv"] = list(tail)
        res["where"] = where
        sv = self.ctx.secret_values
        res["stdout"] = scrub(res["stdout"], sv)
        res["stderr"] = scrub(res["stderr"], sv)
        return res

    def passive_ok(self, argv):
        for pat in self.passive:
            if len(pat) != len(argv):
                continue
            if all((p == "*" and PASSIVE_TOKEN.match(a)) or p == a for p, a in zip(pat, argv)):
                return True
        return False

    def observe(self, probe, nonce):
        argv = probe.get("argv")
        if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
            raise LearnError("bad_probe", "shell probes are {\"argv\": [..strings..]}")
        if not self.passive_ok(argv):
            raise LearnError("not_passive", "this argv is not in the charter's passive probe list; "
                             "running an unknown subcommand is an act (rung 6, sandbox)")
        return self._run(argv, "sandbox", nonce)

    def render(self, control, args):
        """argv template elements are literal strings or a whole `{param}` placeholder."""
        values = check_args(control, args)
        out = []
        for el in control.get("argv", []):
            m = re.fullmatch(r"\{([a-z][a-z0-9_]*)\}", el)
            if m:
                name = m.group(1)
                if name not in values:
                    continue  # optional parameter not given
                out.append(values[name])
            else:
                out.append(el)
        return out

    def act(self, control, args, where, nonce):
        argv = self.render(control, args)
        return self._run(argv, where, nonce)

    # ---- state -----------------------------------------------------------
    def snapshot(self, where="sandbox"):
        root = self._cwd(where)
        fields = {}
        for dirpath, dirs, files in os.walk(root):
            dirs.sort()
            for fn in sorted(files):
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                if os.path.islink(full):
                    fields["link:" + rel] = os.readlink(full)
                    continue
                size = os.path.getsize(full)
                if fn.endswith(".json") and size < 1024 * 1024:
                    try:
                        with open(full, "r", encoding="utf-8") as f:
                            data = json.load(f)
                        flatten("json:%s#" % rel, data, fields)
                        continue
                    except (ValueError, UnicodeDecodeError):
                        pass
                fields["file:" + rel] = file_digest(full)
        return fields


def detect_isolation():
    if sys.platform.startswith("linux") and shutil.which("bwrap"):
        return "bwrap"
    if sys.platform == "darwin" and shutil.which("sandbox-exec"):
        return "sandbox-exec"
    return "none"
