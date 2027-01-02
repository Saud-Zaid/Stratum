"""Why S1 of repo_guard-tests is red on windows-2025: show what Git Bash runs. Measures nothing, changes nothing."""
import os, shutil, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(sys.argv[1]).resolve() / "AI-Agent/scripts"
shim = HERE.parent / "agent-shims/git"
T = Path(tempfile.mkdtemp(prefix="diag-"))
v = T / "v"
for d in (v, v / "st"):
    subprocess.run(["git", "init", "-q", str(d)], check=True)
    (d / ".stratum-project").write_text("name: x\n", encoding="utf-8")
(v / "AI-Agent").mkdir()
env = {k: x for k, x in os.environ.items() if not k.startswith("STRATUM_")}
env.update(STRATUM_HOME_REPO=str(v), STRATUM_REPO_GUARD="block", PATH=f"{shim.parent}{os.pathsep}{os.environ['PATH']}")
git = Path(shutil.which("git"))
print("which git:", git)
for rel in ("bin/bash.exe", "usr/bin/bash.exe"):
    p = git.parents[1] / rel
    print(rel, p, p.is_file())
bash = next(p for p in (git.parents[1] / "bin/bash.exe", git.parents[1] / "usr/bin/bash.exe") if p.is_file())
for label, script in (
    ("lookup", 'PATH="$(cygpath -u "$0"):$PATH"; type -a git; echo "PATH=$PATH"; ls -l "$(cygpath -u "$0")"'),
    ("exec", 'PATH="$(cygpath -u "$0"):$PATH" exec git -C "$1" status'),
    ("trace", 'PATH="$(cygpath -u "$0"):$PATH"; sh -x "$(cygpath -u "$0")/git" -C "$1" status'),
    ("direct", 'exec "$(cygpath -u "$0")/git" -C "$1" status'),
):
    r = subprocess.run([str(bash), "-c", script, str(shim.parent), str(v / "st")], env=env, cwd=v,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    print(f"===== {label} rc={r.returncode}\n--- out\n{r.stdout}\n--- err\n{r.stderr}")
