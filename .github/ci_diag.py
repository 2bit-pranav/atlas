import asyncio, os, shutil, subprocess
from agent.platform.windows_shell import inherited_env, _posix_env, _venv_first
from agent.platform.winpaths import _find_posix_shell
def w(m): print("::warning title=diag::" + str(m).replace("\r", "").replace("\n", "%0A")[:3000], flush=True)
w(f"which sh before={shutil.which('sh')} dir={_find_posix_shell()} which after={shutil.which('sh')}")
for name, env in [("os.environ", None), ("inherited", inherited_env())]:
    r = subprocess.run(["sh", "-c", "echo hi; echo err >&2"], capture_output=True, env=env)
    w(f"{name}: rc={r.returncode} out={r.stdout!r} err={r.stderr!r}")
from strands.sandbox.posix_shell import build_shell_env_prefix
pre = build_shell_env_prefix(_posix_env({"X": "1"}))
r = subprocess.run(["sh", "-c", "cd /c && " + pre + "echo hi2"], capture_output=True, env=inherited_env())
w(f"prefix({len(pre)} chars): rc={r.returncode} out={r.stdout!r} err={r.stderr[-800:]!r}")
w(f"env vars={len(os.environ)} prefix tail: " + pre[-300:])
