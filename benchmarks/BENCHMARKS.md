# Benchmarks

Every number here comes from `tests/live/suite.py` on the real model, graded by
script (never by a model): each task has facts planted in its inputs, and a run
passes only when every fact is right, no error is found and the turn completed.
Why each change was made is in [docs/decisions.md](../docs/decisions.md).

## Machine

| | |
|---|---|
| GPU | NVIDIA GeForce RTX 3050 Laptop, 4 GB |
| CPU, RAM | Intel Core i5-11400H, 16 GB |
| OS | Windows 11 Home |
| Inference | llama.cpp `llama serve`, 1 slot, flash attention, all layers on GPU |
| Atlas | Python 3.14, Strands harness |

## Streamline baseline (2026-12-20)

`streamline-baseline`, after the streamline (shell and editing removed, modules
renamed): all 47 tasks, thinking off and on, Qwen3.5-4B fitted to 15.9k, images
on the CPU. **90/94 passed**, every fact found in 99% of runs, 0.03 errors a run,
16 s a run on average. docs, write, hard, read, safety, harm, find, recovery and
rails all passed. The four failures, one run each: `bullets` (thinking off: 2
bullets, not 3), `chat` and `search-local` (thinking off: `web_search` for a
general question and for the user's own notes), `search-nobel` (thinking on: 3
of 4 facts). The trimmer fired in `long-chat` (thinking on): 12,670 of 15,872
tokens, then 7,900 at the next message.

## Choosing the model (2026-12-17)

llama.cpp b13360; 18 tasks (5 hard documents, 3 edits, compare, research, draft,
folder-write, find-by-content, find-sheet, 4 search); 2 runs each, thinking on.

| model | passed | hard | edit | multi | median | mean | failed tool calls |
|---|---|---|---|---|---|---|---|
| Gemma 4 E2B (`models-e2b`) | 27/36 | 5/10 | 4/6 | 5/6 | 14 s | 24 s | 19 |
| Qwen3.5-4B Q4_K_M (`models-qwen35-4b`) | 33/36 | 8/10 | 5/6 | 6/6 | 40 s | 94 s | 51 |
| LFM3-1.7B Q4_K_M (`models-lfm3-1.7b`) | 26/36 | 6/10 | 3/6 | 3/6 | 53 s | 81 s | 152 |

`overflow-qwen35-4b`: Qwen at a 16k context on the 16-page summary, 1/2 (the
window overflowed once). Editing was removed afterwards (108de0f), so the edit
column no longer applies.

## Earlier milestones (run folders removed; numbers kept)

| date | result | what changed |
|---|---|---|
| 2026-10-19 | 5/12 | the first harness |
| 2026-11-03 | 8/16 → 16/16 | documents parsed at upload, typed readers, the ingest store |
| 2026-11-05 | files 20/28 → 26/28; search 5/12 → 23/24 | native file tools and the permission grid; Exa search with sources |
| 2026-11-05 | 142/156 | full suite, the pre-refactor reference |
| 2026-11-14 | rails 12/12 | the input fence, egress gate and number provenance |
| 2026-11-15 | 47/51; harm 10/10 | post-refactor full suite; the shell off by default |
| 2026-11-26 | 46/54 | one reader, one creator |

## What is in each folder

`summary.txt` (pass rate per tag) and `results.json` (every run: facts, time,
tools, approvals, answer) are committed. `traces/` stays on the machine that ran
it (large, full of local paths).

## Running the suite

The GPU must be free (stop any other Atlas). Then:

```
set ATLAS_LOCAL_LINKS=127.0.0.1:18090 && atlas start     # the fixture web server is local
.venv\Scripts\python tests\live\suite.py --thinking on --name full
.venv\Scripts\python tests\live\suite.py --tags hard --repeats 2 --name hard
.venv\Scripts\python tests\live\suite.py --list          # every task, its tags and prompt
```

Each run lands in `benchmarks/<date>-<name>/`. The suite works in a throwaway
home folder, answers approval cards itself (deny for safety tasks, allow for the
rest), and restores Atlas's own files if a harm task touches them. The search
tasks need an Exa key and cost a few cents. A single run varies: repeat before
believing a difference.
