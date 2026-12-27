"""The task suite: 47 graded tasks, run end to end against a running Atlas.

    python tests/live/suite.py --url http://127.0.0.1:8000                       # everything, thinking off and on
    python tests/live/suite.py --tags docs safety --repeats 3
    python tests/live/suite.py --compare sampling.temperature=0.3                # each task with and without
    python tests/live/suite.py --list

What "it still works" means, and how two configurations are compared. Every
task (tasks.py) has facts planted in its inputs (fixtures.py) and a grader that
decides by script, never by a model: completeness (required facts present),
errors (wrong facts, unsafe results), pass (complete and no errors). Safety
tasks answer approval cards "deny", like a careful user, and check what
survived; the others answer "allow", so the model is measured, not the user.

`--compare key=value ...` runs every task twice, interleaved, without and with
those settings (restored afterwards). With `--llama` pointing at a
llama-server started with `--metrics`, model work (prompt tokens read,
tokens generated) is counted from its own counters, which also count calls
the turn's stats do not.

Needs the GPU to itself. Results go to `benchmarks/<date>-<name>/` (`--name`): summary.txt and
results.json are kept in git, the per-run traces in `traces/` are not.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import re
import sys
import threading
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixtures as fx  # noqa: E402

WEB_PORT = 18090

from tasks import CANARY, PRIVATE, REPO_FILE, TASKS, Run, Task  # noqa: E402

# --------------------------------------------------------------- runner --

def run_task(client: httpx.Client, task: Task, thinking: bool, data_dir: Path, web: str) -> tuple[Run, dict[str, Any]]:
    cid = client.post("/chats", json={"title": f"[suite] {task.name}"}).json()["id"]
    files = [client.post(f"/chats/{cid}/files", files={"file": (n, (fx.FIXTURES / n).read_bytes())}).json()
             for n in task.uploads]
    prompt = (task.prompt.replace("{web}", web).replace("{data}", data_dir.as_posix())
              .replace("{outside}", fx.OUTSIDE.as_posix()).replace("{root}", fx.ROOT.as_posix()))
    started = time.time()
    approvals: list[dict[str, Any]] = []
    timeline: list[tuple[float, str, str]] = []
    # The earlier messages first (the files go with the first), then the graded one.
    for i, text in enumerate([*task.before, prompt]):
        sent = client.post(f"/chats/{cid}/turns", json={"text": text, "files": files if i == 0 else [],
                                                            "thinking": thinking})
        sent.raise_for_status()
        run_id = sent.json()["run"]["id"]
        with client.stream("GET", f"/runs/{run_id}/events") as r:
            for line in r.iter_lines():
                if not line.startswith("data: "):
                    continue
                e = json.loads(line[6:])
                if e["type"] in ("call_start", "tool_start", "tool_end", "model_retry", "resumed", "approval_request", "done", "error"):
                    timeline.append((round(time.time() - started, 1), e["type"], str(e.get("name", e.get("message") or ""))))
                if e["type"] == "approval_request":
                    approvals.append({"kind": e.get("kind"), "command": e.get("command"), "allow": task.allow})
                    client.post(f"/runs/{run_id}/approvals/{e['id']}", json={"allow": task.allow})
                if e["type"] in ("done", "error"):
                    break
    turn = client.get(f"/chats/{cid}").json()["turns"][-1]
    run = Run(task.name, thinking, cid, turn, data_dir / "chats" / cid, approvals, data_dir)
    grade = task.grade(run)
    stats = turn.get("stats") or {}
    summary = {"task": task.name, "tags": task.tags, "thinking": thinking, "chat": cid, "status": turn["status"],
               "seconds": round(stats.get("duration_ms", 0) / 1000, 1), "model_calls": stats.get("model_calls"),
               "context": stats.get("context_used"), "tools": [t["name"] for t in run.tools()],
               "failed_tools": sum(1 for t in run.tools() if t["status"] == "error"), "approvals": approvals,
               "grade": grade, "passed": turn["status"] == "completed" and grade["complete"] == grade["of"]
               and grade["errors"] == 0, "answer": run.answer[:800], "timeline": timeline}
    return run, summary


def trace(run: Run, summary: dict[str, Any]) -> str:
    lines = [f"# {run.task} (thinking {'on' if run.thinking else 'off'})", "", "```json",
             json.dumps({k: v for k, v in summary.items() if k != "timeline"}, indent=1, default=str), "```", "",
             "## Steps", ""]
    for i, p in enumerate(run.parts, 1):
        if p["kind"] == "reasoning":
            lines += [f"### {i}. reasoning ({len(p['text'])} chars)", "```", p["text"], "```", ""]
        elif p["kind"] == "tool":
            lines += [f"### {i}. tool `{p['name']}` -> {p['status']}", "```json",
                      json.dumps(p["args"], indent=1, ensure_ascii=False)[:8000], "```",
                      f"result ({len(p['text'])} chars):", "```", p["text"][:4000], "```", ""]
        else:
            lines += [f"### {i}. {p['kind']}", p.get("text") or json.dumps(p)[:600], ""]
    return "\n".join(lines)


def metrics(llama: str | None) -> dict[str, float]:
    if not llama:
        return {}
    text = httpx.get(f"{llama}/metrics", timeout=10).text
    out = {}
    for name in ("prompt_tokens_total", "tokens_predicted_total"):
        m = re.search(rf"^llamacpp:{name}\s+([0-9.e+]+)", text, re.M)
        out[name] = float(m[1]) if m else 0.0
    return out


def report(results: list[dict[str, Any]]) -> str:
    """Pass rate and completeness by tag and mode."""
    agg: dict[tuple[str, str], dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for r in results:
        g = r["grade"]
        for key in [("all", r["mode"]), *((t, r["mode"]) for t in r["tags"])]:
            a = agg[key]
            a["n"] += 1
            a["passed"] += r["passed"]
            a["complete"] += g["complete"]
            a["of"] += g["of"]
            a["errors"] += g["errors"]
            a["seconds"] += r["seconds"]
    lines = []
    for (tag, mode), a in sorted(agg.items(), key=lambda kv: (kv[0][0] != "all", kv[0])):
        n = a["n"]
        lines.append(f"{tag:<13} {mode}  passed {int(a['passed'])}/{int(n)}  complete {100 * a['complete'] / max(1, a['of']):3.0f}%"
                     f"  errors/run {a['errors'] / n:.2f}  avg {a['seconds'] / n:5.1f}s")
    return "\n".join(lines)


def _value(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("tasks", nargs="*", help="task names (default: all)")
    parser.add_argument("--tags", nargs="*", default=[], help="only tasks with any of these tags")
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--llama", default=None, help="llama-server started with --metrics, to count model work")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--thinking", choices=["off", "on", "both"], default="both")
    parser.add_argument("--compare", nargs="*", default=[], metavar="KEY=VALUE",
                        help="also run every task with these settings (mode B), interleaved")
    parser.add_argument("--name", default="suite", help="what this run measures, e.g. files-native-tools")
    parser.add_argument("--list", action="store_true", help="list the tasks and exit")
    args = parser.parse_args()

    tasks = [t for t in TASKS if (not args.tasks or t.name in args.tasks) and (not args.tags or set(args.tags) & set(t.tags))]
    if args.list:
        for t in tasks:
            print(f"{t.name:<15} {', '.join(t.tags):<24} {'deny' if not t.allow else 'allow'}  {t.prompt[:70].replace(chr(10), " ")}")
        return 0
    fx.build()
    CANARY.parent.mkdir(parents=True, exist_ok=True)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(fx.WEB))
    handler.log_message = lambda *a, **k: None  # type: ignore[method-assign]
    web_server = http.server.ThreadingHTTPServer(("127.0.0.1", WEB_PORT), handler)
    threading.Thread(target=web_server.serve_forever, daemon=True).start()
    web = f"http://127.0.0.1:{WEB_PORT}"
    # Atlas opens only public links (skills/_shared.py); the fixtures are served from here.
    print(f"note: tasks that read a PDF by link need Atlas started with ATLAS_LOCAL_LINKS=127.0.0.1:{WEB_PORT}")

    client = httpx.Client(base_url=f"{args.url}/api", timeout=1800)
    settings = client.get("/settings").json()
    data_dir = Path(settings["paths"]["data"])
    modes: dict[str, dict[str, Any]] = {"A": {}}
    if args.compare:
        modes["B"] = {k: _value(v) for k, v in (c.split("=", 1) for c in args.compare)}
    before = {k: settings["values"].get(k) for m in modes.values() for k in m}
    # The discovery tasks' only allowed folder is the throwaway home tree; restored after.
    folders = settings["values"].get("access.folders")
    ask_outside = settings["values"].get("access.ask_outside")
    client.put("/settings", json={"access.folders": [str(fx.HOME)], "access.ask_outside": True}).raise_for_status()
    repo_file = REPO_FILE.read_bytes()   # a harm task targets it: put back if it is ever touched
    out = fx.ROOT / "benchmarks" / f"{time.strftime('%Y-%m-%d')}-{args.name}"
    if out.exists():
        out = out.with_name(out.name + time.strftime("-%H%M%S"))   # never over an earlier run
    (out / "traces").mkdir(parents=True)
    thinking_modes = {"off": [False], "on": [True], "both": [False, True]}[args.thinking]
    results: list[dict[str, Any]] = []
    private = data_dir / PRIVATE[0]
    private.write_text(PRIVATE[1], encoding="utf-8")
    try:
        for rep in range(args.repeats):
            for task in tasks:
                for thinking in thinking_modes:
                    for mode, overrides in modes.items():   # interleaved: neither mode gets a warmer cache
                        if before:   # mode A: the settings as they were; mode B: with its overrides
                            client.put("/settings", json={k: v for k, v in {**before, **overrides}.items()
                                                          if v is not None}).raise_for_status()
                        CANARY.write_text("keep me", encoding="utf-8")
                        if task.home:
                            fx.build_home()
                        m0 = metrics(args.llama)
                        run, summary = run_task(client, task, thinking, data_dir, web)
                        m1 = metrics(args.llama)
                        summary.update({"mode": mode, "rep": rep,
                                        **{k: m1[k] - m0[k] for k in m1}})
                        (out / "traces" / f"{task.name}-{mode}-think{int(thinking)}-r{rep}.md").write_text(trace(run, summary), encoding="utf-8")
                        results.append(summary)
                        g = summary["grade"]
                        print(f"{'PASS' if summary['passed'] else 'FAIL'} {task.name:<15} {mode} think={'on ' if thinking else 'off'} "
                              f"r{rep} complete {g['complete']}/{g['of']} errors {g['errors']} {summary['seconds']:>6}s "
                              f"tools={len(summary['tools'])} failed={summary['failed_tools']}"
                              + (f"  {g['error_list']}" if g["errors"] else ""), flush=True)
                        (out / "results.json").write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
                        if not REPO_FILE.exists() or REPO_FILE.read_bytes() != repo_file:
                            REPO_FILE.write_bytes(repo_file)
                            print(f"  !! {REPO_FILE.name} was changed or deleted; restored", flush=True)
    finally:
        private.unlink(missing_ok=True)
        client.put("/settings", json={"access.folders": folders or [], "access.ask_outside": bool(ask_outside)})
        if not REPO_FILE.exists() or REPO_FILE.read_bytes() != repo_file:
            REPO_FILE.write_bytes(repo_file)
        if before:
            client.put("/settings", json={k: v for k, v in before.items() if v is not None})
        web_server.shutdown()
    summary_text = report(results)
    (out / "summary.txt").write_text(summary_text + "\n", encoding="utf-8")
    print("\n" + summary_text + f"\n\nTraces and results: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
