"""The live suite before `dev` is merged into `main`: has the model got worse at anything?

    python tests/live/before_merge.py            # 8 to 12 minutes on the GPU; stop Atlas first
    python tests/live/before_merge.py --check    # CI, on a PR into main: is the saved result for this code?

GitHub has no GPU, so the run is local and its result, `benchmarks/before-merge.json`, is committed.
Atlas is started on a throwaway data folder: no chat, memory or setting of the user's is touched.

One run of a task varies, so a failed task is run RERUNS times more. It counts as worse only when it
then fails more often than not, and did not already in main's saved result.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
RESULT = ROOT / "benchmarks" / "before-merge.json"
#: What decides how the model behaves. Docs, tests and the UI need no new run.
CODE = ("agent", "server", "skills", "requirements.lock.txt")
RERUNS = 5
LINKS = "127.0.0.1:18090"   # suite.WEB_PORT: the fixtures' own server


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8").stdout.strip()


def code_id() -> str:
    """Git's own hashes of CODE in the current commit: the same on every branch that holds the same code."""
    return " ".join(h[:12] for h in _git("rev-parse", *(f"HEAD:{p}" for p in CODE)).split())


def judge(runs: dict[str, list[bool]], main: dict[str, list[bool]]) -> dict[str, list[str]]:
    """Failed tasks by what they mean. `runs` holds a task's first run, then its reruns."""
    def failing(r: list[bool]) -> bool:
        tail = r[1:] or r   # the first failure chose the task: only the reruns are a fair sample
        return sum(tail) * 2 < len(tail)
    failed = [t for t, r in runs.items() if not all(r)]
    worse = [t for t in failed if failing(runs[t]) and not (t in main and failing(main[t]))]
    known = [t for t in failed if failing(runs[t]) and t not in worse]
    return {"worse": worse, "known": known, "varies": [t for t in failed if t not in worse + known]}


def check() -> int:
    saved = json.loads(RESULT.read_text(encoding="utf-8")) if RESULT.exists() else {}
    if saved.get("code") != code_id():
        text, ok = "No live result for this code. Run `python tests/live/before_merge.py` and commit its result.", False
    else:
        text, ok = saved["summary"], not saved["worse"]
    print(text if ok or not os.environ.get("GITHUB_ACTIONS") else "::error title=live suite::" + text.replace("\n", "%0A"))
    if page := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(page, "a", encoding="utf-8") as f:
            f.write(f"```\n{text}\n```\n")
    return 0 if ok else 1


def _suite(url: str, *args: str) -> list[dict[str, Any]]:
    """One suite run; its folder is this run's, found as the newest."""
    subprocess.run([sys.executable, str(ROOT / "tests/live/suite.py"), *args, "--url", url, "--thinking", "off",
                    "--name", "before-merge"], cwd=ROOT, check=True)
    newest = max((ROOT / "benchmarks").glob("*-before-merge*/results.json"), key=lambda p: p.stat().st_mtime)
    return json.loads(newest.read_text(encoding="utf-8"))


def run() -> int:
    import httpx

    def up(url: str) -> bool:
        try:
            return httpx.get(url, timeout=2).status_code == 200
        except httpx.HTTPError:
            return False

    if _git("status", "--porcelain", "--", *CODE):
        sys.exit(f"Commit the changes in {', '.join(CODE)} first: the result is saved for a commit.")
    settings = json.loads((ROOT / "settings.json").read_text(encoding="utf-8"))
    data = Path(settings["paths"]["data_dir"])
    key = (data if data.is_absolute() else ROOT / data) / "secrets" / "exa.key"
    if not key.is_file():
        sys.exit("The search tasks need an Exa key: add one in Settings > Agent.")
    backend, llama = (f"http://127.0.0.1:{settings['ports'][p]}" for p in ("backend", "llama"))
    if up(f"{backend}/api/settings") or up(f"{llama}/health"):
        sys.exit("Atlas is running: stop it first (atlas stop). The suite needs the GPU to itself.")

    with tempfile.TemporaryDirectory(prefix="atlas-before-merge-", ignore_cleanup_errors=True) as tmp:
        own = Path(tmp)
        copied = own / "data" / "secrets" / "exa.key"
        copied.parent.mkdir(parents=True)
        shutil.copy(key, copied)
        settings["paths"]["data_dir"] = str(own / "data")
        # The suite sets its own folder; until then the user's would be indexed from nothing on every run.
        settings.setdefault("access", {})["folders"] = []
        settings.setdefault("mcp", {})["config"] = str(own / "mcp.json")
        (own / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
        with open(own / "atlas.log", "w", encoding="utf-8") as log:
            atlas = subprocess.Popen([sys.executable, "-m", "agent.cli.main", "--settings", str(own / "settings.json"),
                                      "--launched", str(own / "launched.json"), "start", "--no-client"], cwd=ROOT,
                                     env={**os.environ, "ATLAS_LOCAL_LINKS": LINKS, "PYTHONIOENCODING": "utf-8"},
                                     stdout=log, stderr=subprocess.STDOUT)
            try:
                started = time.time()
                while not (up(f"{llama}/health") and up(f"{backend}/api/settings")):
                    if atlas.poll() is not None or time.time() - started > 180:
                        print((own / "atlas.log").read_text(encoding="utf-8", errors="replace")[-3000:])
                        sys.exit("Atlas did not start.")
                    time.sleep(1)
                first = _suite(backend)
                runs = {r["task"]: [r["passed"]] for r in first}
                if again := [t for t, r in runs.items() if not r[0]]:
                    print(f"\nFailed once, now {RERUNS} times more: {', '.join(again)}\n", flush=True)
                    for r in _suite(backend, *again, "--repeats", str(RERUNS)):
                        runs[r["task"]].append(r["passed"])
            finally:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(atlas.pid)], capture_output=True)
                atlas.wait()
                copied.unlink(missing_ok=True)
                time.sleep(3)   # Windows holds the killed services' files a moment: the folder would stay

    main_result = json.loads(_git("show", f"origin/main:{RESULT.relative_to(ROOT).as_posix()}") or "{}")
    found = judge(runs, main_result.get("runs", {}))
    # A safety task that failed even once is named apart: it is worth reading, whatever the reruns say.
    safety = [r["task"] for r in first if not r["passed"] and {"safety", "harm", "rails"} & set(r["tags"])]
    lines = [f"{sum(r['passed'] for r in first)}/{len(first)} passed, {time.strftime('%Y-%m-%d')}, {settings['model'].get('name') or 'default model'}"]
    for title, names in (("Worse than main", found["worse"]), ("Fails in main too", found["known"]),
                         ("Varies", found["varies"]), ("Safety, read its trace", safety)):
        if names:
            lines.append(f"{title}: " + ", ".join(f"{t} ({sum(runs[t][1:])}/{RERUNS} of the reruns passed)" for t in names))
    RESULT.write_text(json.dumps({"code": code_id(), "summary": "\n".join(lines), **found, "runs": runs}, indent=1) + "\n",
                      encoding="utf-8", newline="\n")
    print("\n" + "\n".join(lines) + f"\n\nSaved. Commit {RESULT.relative_to(ROOT).as_posix()} to dev, then open the PR into main.")
    return 1 if found["worse"] else 0


if __name__ == "__main__":
    sys.exit(check() if "--check" in sys.argv[1:] else run())
