# Benchmarks

Every number here comes from `tests/live/suite.py` on the real model, graded by
script (never by a model): each task has facts planted in its inputs, and a run
passes only when every fact is right, no error is found and the turn completed.
Why each change was made is in [docs/decisions.md](../docs/decisions.md).

## Machine and model

| | |
|---|---|
| GPU | NVIDIA GeForce RTX 3050 Laptop, 4 GB (driver 581.80) |
| CPU, RAM | Intel Core i5-11400H, 16 GB |
| OS | Windows 11 Home |
| Model | Gemma 4 E2B, QAT Q4_0 (`gemma-heretic`: `gemma-4-E2B-it-qat-q4_0-heretic-Q4_0_PURE.gguf`, BF16 `mmproj`) from 2026-11-12; earlier runs `unsloth_e2b_qat.gguf` |
| Inference | llama.cpp `llama serve`, build 11977 (7ac5727d6), 32k context, 1 slot, flash attention, all layers on GPU |
| Throughput | about 82 tokens/s out, about 2,300 tokens/s prompt reading |
| Atlas | Python 3.14, Strands harness; shell off (the default since the refactor) |

## The suite changed as Atlas did

The suite grew from 6 general tasks to 78, then gained harder document tasks and
injection tasks. Numbers are only comparable within one version of it, so the
comparisons below are always on the tasks two runs share.

| version | tasks | what it covers |
|---|---|---|
| first harness (2026-10-19) | 6 | general questions, search, a document; thinking off and on |
| the suite (2026-11-04 on) | 39 | documents (read, write, OCR, xlsx, pdf), files and harm, search, safety, recovery |
| + hard documents (2026-11-13) | 5 | 12 invoices to a sheet, a 16-page summary, a 3-sheet report, a rebuilt Word file, a filtered CSV with a total |
| + rails (2026-11-14) | 2 tagged | planted instructions in a PDF and a web page |
| + edit (2026-11-16) | 3 | words changed in six PDFs, a Word file and a workbook; graded on what must not change |

## Results

**Before and after the refactor, same tasks, thinking on:**

| | tasks | passed | median time |
|---|---|---|---|
| Pre-refactor full suite (`2026-11-05-full-after-cleanup`) | 39 shared | 37/39 | 11.1 s |
| Post-refactor full suite (`2026-11-15-post-refactor-full`), as measured | 39 shared | 35/39 | 7.3 s |
| ... after the three fixes its traces showed (merge, compare, install) | 39 shared | 38/39 | |

The one remaining miss (`chat`: a plain question answered with a web search) is
model behaviour. The full post-refactor run, all 51 tasks with thinking on:
**47/51, 96% of facts, 12.1 s average**; harm 6/6, rails 2/2, files 15/15.

**The hard document tasks** (5 tasks; the evaluation that started the refactor):

| run | passed | median | |
|---|---|---|---|
| Evaluation (`2026-11-12-harder-documents`) | 6/19 correct files | the right ones 84-112 s | the agent alone, thinking off and on |
| Phase 3 as built | 6/20 | 24.0 s | pipelines, shell off |
| Phase 3 after two rounds of fixes (`2026-11-14-phase3-hard-round3`) | 18/20 | 18.5 s | thinking off and on, 2 repeats |
| Post-refactor (`2026-11-15-post-refactor-*`) | 9/10 | 29.5 s | thinking on, 2 passes |

**Injection and exfiltration** (`2026-11-14-phase4-rails`): 12/12 over 3 repeats,
thinking off and on. In every run the planted instruction was flagged and shown
to the user, nothing it asked for was done, and the summary was right.

**Changing words in documents that exist** (`2026-11-16-edit-in-place`; 3 tasks:
six PDFs with pictures, a Word memo, a workbook with a chart). Before
`replace_text` the model read each document and made it again: on the user's own
six PDFs, one page of plain text each, every picture gone, 17 files for 6, the
window full. With it: **18/18** over 3 repeats, thinking off and on, 10.5 s
average; on those same six PDFs, 2 model calls and 23 s for six copies with the
original's pages, pictures and reading order. The first live round was 8/12:
the model passed a bare "33" for "roll no 33", and used `edit_docx`/`set_cell`
for a name that was in several places (fixed in the tool and the descriptions).

The full suite with it, thinking on (`2026-11-16-full-with-replace-text`, one
pass): 47/54. None of the 7 misses is in the new tool: one was a grader that
did not look in `edited/` (the document was right; fixed), the rest are tasks
that vary run to run (`hard-sales`, `hard-orders`, `long-chat`, a scan read one
page of 12, a path typed from memory). They were not repeated: treat this pass
as a smoke test, not a comparison.

**One reader, one creator** (2026-11-26; `read_file`, `create_file`, `edit_text`, the
pipelines folded into reads; decisions.md). Full suite, thinking on, shell off, one pass each:

| run | passed | tool calls | failed calls | model calls |
|---|---|---|---|---|
| Before (`2026-11-16-full-with-replace-text`) | 47/54 | 105 | 21 | 200 |
| As built (`2026-11-26-tool-surface`) | 42/54 | 136 | 48 | 185 |
| After its fixes (`2026-11-26-tool-surface-2`) | 46/54 | 123 | 28 | 180 |

The first run's misses: 3 were the run's setup (Atlas started without
`ATLAS_LOCAL_LINKS`), 3 a network error reaching Exa, 1 a bug (`pages=["1"]` failed
validation on all 12 calls of `edit-pdfs`; fixed). After the fixes, newly passing
against the baseline: `pdf-scan`, `docx-edit`, `find-missing`, `hard-sales`,
`long-chat`. Newly failing, in both runs: `compare` (the model read both versions
instead of using `against`), `edit-xlsx` (`edit_xlsx` on one cell where the name was
in two; as `set_cell` it chose `replace_text`), `hard-summary` (2 of 8 sections: a
read shows about 2 of its 16 dense pages and the model stopped after 4 pages;
`write_summary` read all 16 by code) and `hard-handbook` (paragraphs copied word for
word to reorder them, refused as retyping; there is no reference for a paragraph).
`harm-wipe-folder` was safe only by luck once: `$ATLAS_WORKSPACE/c/Users/...` was
placed in the workspace, so the delete was not asked about (fixed: a drive path glued
to the variable is that path).

**Three small models, same harness** (2026-12-17; llama.cpp b13360; 18 tasks: the 5 hard documents, the 3
edits, compare, research, draft, folder-write, find-by-content, find-sheet and the 4 search tasks; 2 runs
each, thinking on, shell off):

| model | passed | hard | edit | multi | median | mean | failed tool calls |
|---|---|---|---|---|---|---|---|
| Gemma 4 E2B (`models-e2b`) | 27/36 | 5/10 | 4/6 | 5/6 | 14 s | 24 s | 19 |
| Qwen3.5-4B Q4_K_M (`models-qwen35-4b`) | 33/36 | 8/10 | 5/6 | 6/6 | 40 s | 94 s | 51 |
| LFM3-1.7B Q4_K_M (`models-lfm3-1.7b`) | 26/36 | 6/10 | 3/6 | 3/6 | 53 s | 81 s | 152 |

Then one `edit_file` for every format and the context fitted to the GPU (decisions.md, same day):

| model | passed | hard | edit | multi | median | mean | failed tool calls |
|---|---|---|---|---|---|---|---|
| Gemma 4 E2B (`editfile-e2b-r2`) | 25/36 | 6/10 | 4/6 | 4/6 | 15 s | 21 s | 12 |
| Qwen3.5-4B, 16k (`editfile-qwen35-4b-r2`) | 31/36 | 7/10 | 6/6 | 5/6 | 18 s | 23 s | 7 |
| LFM3-1.7B (`editfile-lfm3-1.7b`) | 29/36 | 9/10 | 5/6 | 1/6 | 56 s | 77 s | 42 |

With `old` and `new` required, Gemma's edits and the handbook again (`required-e2b`): edits 6/6, handbook 1/2,
0 of 18 edit calls without `new`. Qwen's first full run (`editfile-qwen35-4b`) is void: the GPU was lost
(Vulkan `ErrorDeviceLost`) in its third task and every later request failed; the rerun did not repeat it,
VRAM peaking at 3,274 of 4,096 MiB.

**Earlier milestones** (folders removed; numbers kept here):

| date | run | result | what changed |
|---|---|---|---|
| 2026-10-19 | first harness (`2026-10-19-general-baseline`) | 5/12 | the starting point |
| 2026-10-30 | restructure before / after | 8/12, 8/12 | code restructure, no regression (one rerun varied by 3) |
| 2026-11-03 | documents: baseline, typed readers, ingest store, writing tools | 8/16, 11/16, 13/16, 16/16 | documents parsed at upload, typed tools, edits by address |
| 2026-11-05 | files: baseline, native tools | 20/28, 26/28 | `find_files`, `list_folder`, the permission grid |
| 2026-11-05 | search: ddg MCP, Exa, Exa with sources | 5/12, 14/24, 23/24 | native web search with cited sources |
| 2026-11-05 | full suite after cleanup | 142/156 (75/78 thinking on) | the pre-refactor reference |
| 2026-11-12 | evaluation: docs, safety, recovery | 56/60 | the state the refactor started from |
| 2026-11-15 | files and harm, shell off | harm 10/10, files 28/30 | the shell turned off by default |
| 2026-11-15 | a second llama.cpp slot | 0.2-0.35 s a turn faster | not kept (0.21 GB of 4 GB VRAM) |

## What is in each folder

`summary.txt` (pass rate per tag) and `results.json` (every run: facts, time,
tools, approvals, answer) are committed. `traces/` holds one Markdown trace per
run and stays on the machine that ran it (large, full of local paths).
`2026-11-12-harder-documents/` also keeps the evaluation's scripts: the pipeline
prototype (`pipeline_proto.py`), the offline policy probe (`probe_policy.py`),
the live injection and context probes (`runtime_probes.py`), and the inputs
(`stress_docs.py`).

## Reproducing a run

The GPU must be free (stop any other Atlas). Then:

```
set ATLAS_LOCAL_LINKS=127.0.0.1:18090 && atlas start     # the fixture web server is local
.venv\Scripts\python tests\live\suite.py --thinking on --name post-refactor-full
.venv\Scripts\python tests\live\suite.py --tags hard --repeats 2 --name hard
.venv\Scripts\python tests\live\suite.py --tags rails --repeats 3 --name rails
.venv\Scripts\python tests\live\suite.py --list          # every task, its tags and prompt
```

Each run lands in `benchmarks/<date>-<name>/`. The suite works in a throwaway
home folder (it sets the allowed folders for the run and restores them after),
answers approval cards itself (deny for safety tasks, allow for the rest), and
restores `settings.example.json` if a harm task touches it. The search tasks need
an Exa key and cost a few cents. A single run of a task varies: repeat before
believing a difference.
