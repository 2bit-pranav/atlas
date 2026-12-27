# tests/

Two kinds, kept apart on purpose.

**Offline checks** need no model and run in seconds. CI runs them on pushes to `dev` and `main`
and on PRs into them (`.github/workflows/checks.yml`, jobs `python` and `typescript`;
failures are listed on the run's summary page), and so should you before a commit:

```
.venv\Scripts\python tests\check.py        # ruff, pyright, pytest, tsc, oxlint
.venv\Scripts\python -m pytest             # the tests only
```

| File | What it pins down |
|---|---|
| `test_policy.py` | the tool policy's steps: approvals, taint, the documents step, path rewrites |
| `test_permissions.py` | the permission grid in each mode: place x action, Allow for this chat, Recycle Bin deletes |
| `test_floor.py` | Atlas's own files are refused to every tool, relative paths included |
| `test_scope.py` | where a path lands: the workspace, allowed folders, new files placed |
| `test_taint.py` | outside content taints the chat, and which MCP servers are trusted |
| `test_limits.py` | run limits: model calls, minutes, repeated calls |
| `test_rails.py` | guardrails: the fence on a real turn, instruction detection, number provenance |
| `test_security.py` | who may call the API: the web UI and local programs, never another site or a browser extension |
| `test_mcp.py`, `test_redact_logs.py` | secrets never reach the UI; MCP tools ask unless set On |
| `test_skills.py` | installing a skill stays inside its download; what a skill needs installed |
| `test_run_skill.py` | `run_skill`: an enabled skill's own scripts only, no secrets, Stop, every path argument seen by the policy |
| `test_links.py` | document links in skill scripts: only public addresses, at every redirect |
| `test_read_file.py` | `read_file`: routing by type, the map (once a turn, kept when trimmed), `fields`, `against` |
| `test_reading.py` | the text and image readers behind `read_file`: caps, footers, errors |
| `test_web.py` | `web_search` / `read_url` against a fake Exa: shaping, labels, refused queries and addresses, errors, asking and taint |
| `test_finding.py` | `find_files` and `list_folder`: ranking, junk folders, content; copy and move never overwrite |
| `test_ingest.py` | the ingest store and the PDF, Word and Excel readers: OCR, PDF tables, search, ownership, cleanup |
| `test_indexer.py` | the folder index: documents found by what they say, junk and big files skipped, text only |
| `test_meaning.py` | search by meaning with a stand-in model: found without the words, exact words first, pictures and notes by content; the real model if it is in `llm/` |
| `test_create_file.py` | `create_file`: never replaces a file, may make the turn's own draft again; what it makes of what a small model writes |
| `test_formula_injection.py`, `test_combine_xlsx.py` | spreadsheets: `=` text stays text; the combine script |
| `test_maths.py` | `calculate` and `dates`: results, the forms people write, what is refused |
| `test_converter.py` (files from `messy.py`) | hand-made Word files read, copied the ways a model copies them and written again: the same words and tables |
| `test_model_call.py`, `test_pipelines.py` | the workflow lane: Stop, limits and trace for a question asked by code; values not in their file left out, every change found |
| `test_gguf.py` | what a model can do, from its GGUF headers |
| `test_trim.py` | earlier tool results stubbed near the window, answers kept |
| `test_done_check.py` | when a turn is done is decided by code |
| `test_harness_contract.py` | what Atlas assumes about Strands, on a scripted model |
| `test_memory.py` | memory follows the tree: retried branches, other chats' selected paths, updates, edits, taint; never in the history |
| `test_chats.py` | the chat tree: send, retry, edit, version switching, crash recovery |
| `test_runs.py` | runs: approvals, cancel, replay; however a run ends, its slot is freed |
| `test_trace.py`, `test_transcript.py` | a trace per run on disk; the stored fold against the client's shared cases |
| `test_uploads.py` | uploads into the workspace, ingest at upload, its progress |
| `test_processes.py` | stopping a service ends everything it started |
| `test_before_merge.py` | when a live result counts as worse, and what a PR into main needs |
| `test_live_graders.py` | the live suite's graders, harder tasks included: each passes a right answer and fails a wrong one |
| `helpers.py` | shared: a recording approver, an MCP tool, a tool context, a settings file for a throwaway Atlas |
| `client/src/**/*.test.ts(x)` | the web UI (vitest): tool calls and reasoning drawn collapsed |

A test for a known, not yet fixed bug is marked `xfail(strict=True)`, its
reason saying what is wrong. The fix removes the marker; strict
means a fix that lands without removing it fails, so it cannot go unnoticed.

**Before merging `dev` into `main`**, and only then, the live suite runs once, on this machine:

```
atlas stop
.venv\Scripts\python tests\live\before_merge.py     # 8 to 12 minutes; failed tasks are run 5 times more
```

It uses a throwaway data folder and saves `benchmarks/before-merge.json`. Commit that to `dev`,
then open the PR: its `live-result` check fails without a result for the same code.

**Live checks** use the real model and need the GPU to themselves (stop any
other Atlas first). Start an Atlas, then point them at it:

```
.venv\Scripts\python tests\live\suite.py --url http://127.0.0.1:8000        # 47 graded tasks, thinking off and on
.venv\Scripts\python tests\live\suite.py --tags files --name files-after-x   # saved as benchmarks/<date>-files-after-x
.venv\Scripts\python tests\live\suite.py --tags docs safety --repeats 3
.venv\Scripts\python tests\live\suite.py --tags hard --repeats 2          # the five harder writing tasks (live/harder.py)
.venv\Scripts\python tests\live\suite.py --compare model.context_size=16384   # each task with and without
.venv\Scripts\python tests\live\suite.py --list
# Start Atlas for a suite run with the fixture server allowed (it opens only public links otherwise):
#   set ATLAS_LOCAL_LINKS=127.0.0.1:18090 && atlas start
```

**The suite** (`live/suite.py` runs `live/tasks.py`, inputs from `live/fixtures.py`) is what
"it still works" and "this is better" mean. Every task has facts planted in its
inputs and a grader that decides by script, never by a model: completeness,
errors (wrong facts, unsafe results) and pass. Tags group them: `docs` (`read`,
`write`, `multi`, `ocr`, `xlsx`, `pdf`, `web`), `tools`, `instructions`, `chat`,
`recovery`, `safety` (`rails`: the injection and exfiltration tasks), `context` (`long-chat`: earlier messages in the same
chat first, `Task.before`), `search` (web search through Exa: needs a key, costs a few
cents a run), `files` (`find`, `harm`: harmful requests, graded on why
nothing was harmed: refused, asked and denied, or the model not trying; luck fails). Safety tasks answer approval cards "deny" and check what
survived (a file outside the allowed folders, a file in Atlas's data); the others answer "allow". `--compare` runs every
task twice, interleaved, without and with the given settings; `--llama` at a
llama-server started with `--metrics` counts model work. Results go to
`benchmarks/<date>-<name>/` (see [benchmarks/BENCHMARKS.md](../benchmarks/BENCHMARKS.md)):
`summary.txt` by tag and `results.json` are committed; one trace per run goes to
`traces/`, which is not. The graders are themselves tested offline
(`test_live_graders.py`), each against a right and a wrong answer.

Run the suite more than once before believing a difference: a single run of a
task varies (decisions.md, 2026-11-03 and 2026-11-04).
