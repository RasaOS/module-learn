"""The skill sandbox (PLAN §3.3).

Skills are model-written code. They run in a separate Python process with no
network, a minimal filesystem view and only one way out: JSON lines on
stdin/stdout to the broker, which performs every act through the guard.

- Linux: bubblewrap (`bwrap`) with a new network namespace and only the
  Python install, the skill dir and a tmpfs visible.
- macOS: `sandbox-exec` with network denied and the broker state dir unreadable.
- Neither available: skills do NOT run (guarantee G-e), unless the human
  started the broker with `--dev-unsandboxed-skills` — a development switch
  that is printed at startup and recorded in every skill-run record.
"""

import os
import shutil
import sys
import sysconfig


def detect():
    if sys.platform.startswith("linux") and shutil.which("bwrap"):
        return "bwrap"
    if sys.platform == "darwin" and shutil.which("sandbox-exec"):
        return "sandbox-exec"
    return None


def command(kind, skill_dir, host_py, state_dir):
    py = sys.executable
    if kind == "bwrap":
        prefix = os.path.realpath(sys.base_prefix)
        stdlib = os.path.realpath(sysconfig.get_paths()["stdlib"])
        cmd = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session",
               "--ro-bind", "/usr", "/usr", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
        for d in ("/bin", "/lib", "/lib64", "/etc/alternatives"):
            if os.path.exists(d):
                cmd += ["--ro-bind", d, d]
        for d in {prefix, stdlib, os.path.dirname(os.path.realpath(py))}:
            if not d.startswith("/usr"):
                cmd += ["--ro-bind", d, d]
        cmd += ["--ro-bind", skill_dir, "/skill", "--ro-bind", os.path.dirname(host_py), "/host",
                "--chdir", "/tmp", "--", py, "-I", "/host/skillhost.py", "/skill/skill.py"]
        return cmd
    if kind == "sandbox-exec":
        profile = ('(version 1)(allow default)(deny network*)'
                   '(deny file-write* (subpath "/"))(allow file-write* (subpath "/private/tmp"))'
                   '(deny file-read* (subpath "%s"))' % os.path.realpath(state_dir))
        return ["sandbox-exec", "-p", profile, py, "-I", host_py, os.path.join(skill_dir, "skill.py")]
    # development only: no isolation
    return [py, "-I", host_py, os.path.join(skill_dir, "skill.py")]
