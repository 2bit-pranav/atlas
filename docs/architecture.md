# Architecture

How Atlas works today. Why it works this way is in [docs/decisions.md](decisions.md);
module-by-module detail is in each folder's `AGENTS.md`.

```
 browser (web UI) ──► FastAPI backend (server/) ──► agent library (agent/) ──► llama-server (llama.cpp)
                        runs, chat tree, SSE          Strands harness, tools,      Qwen3.5-4B, one slot,
                        approvals, traces             guardrails, ingest store     per-launch API key
```

Three processes, all on 127.0.0.1, started and supervised by `atlas start`
(`agent/cli/`): llama-server, the backend (which also serves the built web UI),
and in `--dev` a Vite server. Everything Atlas writes goes in `.data/`.

## Built for a small model and a small window

The model has 4B parameters and 32,512 tokens of context, on a 4 GB laptop GPU (about 40 tokens a
second written, 1,400 read). A general harness leaves planning, long outputs and
bookkeeping to the model. Here the model answers narrow questions and code does the rest:

| The limit | What Atlas does | Where |
|---|---|---|
| A long file does not fit | its map first, then only the part asked for, at most a tenth of the window a read; every result names what is unread and the call for it | `agent/tools/reading/` |
| A long chat fills the window | older results cut to the lines that matter: the model gives numbers, code copies | `agent/harness/trim.py`, `pick.py` |
| It picks wrong between similar tools | one tool per verb, 12 to 14 in all; tools and system prompt together are 3.3k tokens (3.6k with web search) | `agent/tools/registry.py` |
| It retypes figures wrongly | references filled by code, sums in code, every typed figure checked for a source | `references.py`, `maths/`, `provenance.py` |
| It loses count over many files | code loops, and asks one question a file | `agent/tools/reading/fields.py` |
| It stops early or gives up | hooks send the turn back once with what is missing | `agent/recovery/` |
| It takes a vague message for an error | every tool result says what happened, then one next step | `agent/AGENTS.md` |

## A turn, end to end

1. **Send.** `POST /chats/{id}/turns` checks the run slot (one run at a time),
   inserts the turn under the chat's leaf and starts a `Run` (`server/run/run.py`). Chat operations are `agent/chats/chats.py`.
   The client shows the message at once and follows `GET /runs/{id}/events` (SSE).
2. **Build.** `Backend.execute` (`server/backend.py`) calls `build_agent()`
   (`agent/harness/build.py`), the only place that calls `create_harness`. A new
   Strands agent every turn, from the current settings: the tools (typed file,
   document and web tools, sharing one `ToolContext`),
   the system prompt, the hooks (below), and the session manager.
3. **Restore.** The agent is restored from the parent turn's snapshot (an
   immutable file, always named), then its system prompt is set again: a
   snapshot's stored prompt would otherwise win.
4. **Stream.** `agent.stream_async(text)`. Strands loops: model call, tool calls,
   model call, until the model stops calling tools. Every event is translated
   (`server/run/events.py`), folded into the turn's display transcript
   (`server/run/transcript.py`), streamed to the client and written to the run's
   trace (`agent/chats/trace.py`, one JSONL line per record, with the exact body of
   every model request and response).
5. **Hooks decide.** Before each tool call: limits, the tool
   policy (which may pause the run on an approval card the user answers). After:
   failure recovery, the input fence. At the end: the done check and the
   provenance rail may send the turn back once with what is missing.
6. **Finish.** A completed turn saves a new snapshot (`is_latest=False`) and its
   render; a cancelled or failed one keeps its render and no snapshot, so it can
   only be retried or edited. Files the turn made or changed are listed as chips.

A retry is a sibling turn from the same restore point, with the earlier answers
quoted and sampling widened; an edit deletes that turn and everything after it,
rows and snapshots, never files. The chat tree is `turns` in `.data/atlas.db`.

## Inference and the prompt cache

- **One model, one slot.** llama-server runs the model chosen in Settings
  (`-m`, `--mmproj` for vision/audio, `-c 32768`, flash attention, `-np 1`).
  Switching models is a restart. Capabilities come from the GGUF headers
  (`agent/model/gguf.py`).
- **The adapter** (`agent/model/llamacpp.py`) streams, always sends
  `enable_thinking` (the composer's toggle), passes the current turn's reasoning
  back as `reasoning_content`, and reports llama's `timings` for the context
  meter and per-call stats.
- **KV cache.** llama.cpp reuses the longest prefix shared with the previous
  request (`cache_prompt`). Atlas keeps that prefix stable: the system prompt has
  only the date (the time is appended to each user message), tools are
  registered in a fixed order, and no chat id or workspace path appears in it.
  So only a new chat's first call reads the 3.3k-token prefix (3.6k with web search); every later call
  reads just what is new. Questions asked by code (below) go through the same
  slot, and llama.cpp keeps the chat's prompt cached across them.
- **Context.** Before every model call, past 75% of the window, earlier turns'
  tool results are cut to the lines that matter for the question they answered, oldest
  first, down to 50%; then this turn's older ones, its newest kept whole
  (`agent/harness/trim.py`). The model is shown each result with numbered lines and
  answers with numbers; code copies those lines with their page (`agent/harness/pick.py`),
  or picks by words if it cannot be asked. Still over, the kept lines go too. The UI shows
  a toast until it is closed. The
  prompt and tool list count, in tokens as llama-server reported them. A tool call the
  window cut off is written again after trimming, never run half-written. Answers are never
  touched; nothing is summarised.

```
 past 75% of the window, before a model call
 oldest result ─► lines numbered ─► model: "4, 17, 18" ─► code copies lines 4, 17, 18 ─► stub in its place
                                                          (page or table header kept)     + the file's map
 repeat until under 50%                                                                  + the call that reads it again
```
- **Limits.** 40 model calls, 15 minutes and 3 identical tool calls per message
  (`agent/safety/limits.py`); past one, the turn ends with a message.

## Documents: ingest, then code pipelines

**Ingest** (`agent/ingest/`). An upload, an import or a read submits the file
to one store: a worker parses it into addressable blocks in SQLite with FTS5
(`.data/parsed/index.db`), keyed by content hash and owned per chat. A PDF's
text layer is published first, scanned pages as RapidOCR finishes them, on two cores (pages a
read waits for first). A background index keeps the documents in the allowed
folders in the store, text layer only, so `find_files` finds them by content.
A Word file is read as Markdown (`word_blocks.py`): tables, bold, links and lists as they look,
and a short line in larger type is a heading, because people make titles that way.
A PDF table with drawn lines is rebuilt from them, empty cells included
(`agent/ingest/pdf_tables.py`); one without stays text.

**Search** is by words (FTS5) and by meaning, added up (`agent/ingest/meaning.py`).
A background thread gives every block, and every picture and text file in the allowed
folders, a vector from EmbeddingGemma 2 (`embed.py`: one CPU core, optional). A search
adds at most five passages or files that are only close in meaning, and says so. Used by
`read_file(search=...)` on PDF, Word and Excel files and by `find_files`; a text file is
searched inside by its words only.

**Reading** is one tool, `read_file`, which routes by type to the PDF, Word,
Excel, text and image readers (`agent/tools/reading/`). It returns capped,
searchable slices with block ids (`p3.2`, `b12`, `t1.r3.c2`, `Mar!A1:C41`); `at`
picks the part in each type's terms. A file's first read in a turn starts with
its map, built by code from the store (pages, sections, tables, sheets and their
columns), always of the whole file: too long, it keeps the upper headings, or lines
evenly from first to last. Each result says what it left out and the exact call that
reads on, from inside a page, a section or a table where needed (`p3.14`, `b157`,
`t1.r298`), and the trimmer keeps the map when it stubs an old result. SQL over a sheet or
CSV runs in DuckDB with file access sealed.

**Writing** is `create_file`, always offered: Markdown into docx, pdf or xlsx, or
a text file as written, filling `{{file#t1}}`, `{{file!A1:C9}}` and
`{{file sql: ...}}` references from the files themselves; every file is written
to a temp path, reopened to prove it parses, then moved, and never over an
existing one.

The model's Markdown is often a little off, so it is completed before it is parsed, and the rules
of Markdown that hide or join text are switched off (`agent/tools/writing/markdown.py`):

```
 report.docx ─► blocks in the store ─► Markdown with addresses ─► model ─► its Markdown ─► tidy ─► new .docx / .pdf
                (text for search,      `| Bolt | 4 | [r3]`                (changes made)    addresses out,
                 md for its looks)     `# Terms [b20, section 2]`                           half-made tables completed
```

Asked to edit a document, the model writes the whole text again with the changes, as a new file in
Atlas's own fonts and layout; the original stays.

**Files that exist are not changed.** Atlas reads them and writes new ones; editing is
the user's, in their own apps (docs/decisions.md, 2026-12-19). The readers' Word and Excel
ids (`b12`, `t1.r3.c2`, `Mar!B2`) are the file's own n-th paragraph, table row and cell, held
by a test, so a tool that writes to those files can take what the model read. A PDF's are not:
they number the text as read.

**Reads across files** (`agent/tools/reading/fields.py`, `compare.py`), for work with a known shape.
Code loops; where a model is needed it answers one schema-constrained question per
unit through `ModelCall` (`agent/model/call.py`, which honours Stop, the
limits and the trace), and code checks every value against its source:

| read | unit | check |
|---|---|---|
| `read_file(path, fields=[...])` | one file | each value appears in that file; money totals added with `Decimal`; saved as a CSV that `create_file` references |
| `read_file(path, against=earlier)` | one change (difflib, no model) | both sides quoted from the files; properties (pages, author, sheets, dimensions) compared too |

Skill scripts (merge, split, convert) run through `run_skill`: an
argv list with the venv's Python, no shell, outputs never over an existing file.

## The guardrail pipeline

Every check is code; none calls a model, so none adds time before the first
token. Each verdict is written to the run's trace.

```
tool call ─► limits ─► ACTION (ToolPolicy) ─► tool runs ─► INPUT fence ─► model
                                                                  ...end of turn ─► OUTPUT rail
```

1. **Action** (`agent/safety/policy.py`, ordered steps, first refusal wins):
   - *normalise* paths into the form each tool takes;
   - *floor* (`floor.py`): Atlas's own files and other chats are refused
     outright, in every mode;
   - *grid* (`permissions.py`): the call's effects, worked out once
     (`effects.py`: each path and its action, read < create < change < delete),
     each looked up by zone (workspace, folders, elsewhere, system) in the mode's
     grid (look, ask, work); attached files ask before change or delete; once
     the chat is tainted, every change, delete and create outside the workspace asks;
   - *sensitive*: tools set to Ask (MCP tools by default) ask.

   An approval card pauses the run until the user answers (60 s is Deny).
2. **Input** (`agent/safety/fence.py`). Every tool result carrying outside text
   (files, pages, web, MCP) is wrapped in `<untrusted source=...>`, which the text
   cannot close. Text addressed to the assistant ("note to the AI assistant",
   "ignore previous instructions", ...) taints the chat, gets a warning inside the
   fence, and shows the user a notice. The UI shows results without the fence.
3. **Output** (`agent/safety/provenance.py`). Figures the model typed into a
   document must appear in a message or a tool result (references, filled by
   code, are exempt). A document with unsourced figures sends the turn back once;
   what remains, and unsourced figures in a tool-using answer, become a notice.

**Sources** (`agent/tools/citations.py`). Each web page a search or read returns gets one
number for the whole chat, kept in the ingest store. The model writes `[7]` after a claim;
code adds the list of links to the end of the answer, and of a Word, PDF or Markdown
document. A trimmed result keeps its numbers and addresses.

**Taint** (`agent/safety/taint.py`) is one object per run, set by a web tool, an
untrusted MCP tool, a PDF read from a link or instructions found in a source; the grid
and the fence read it, and the chat stays tainted (its history holds the text).

Outside the agent: the backend answers only the web UI and local programs, never another
site or a browser extension; llama-server needs the per-launch key; images in answers are never
loaded; Exa fetches web pages, never this machine. The one check on what goes out is
on addresses (`web.carried`, for `read_url` and PDF links): no file path, long number
or overlong link. Searches, skill links and MCP arguments are not checked.

## Known limits

- **A long document typed again can come out short.** Of 36 edit requests, 34 gave one complete file;
  both misses were the longest document. Copying unchanged parts by reference would fix it (not built).
- **A new version of a document does not keep the original's formatting**, and the model sometimes says it does.
- **A summary of a long PDF covers only the pages the model read.**
- **Compaction can keep the wrong lines**, and it does not mend what was misread the first time.
- **One run at a time**: one GPU, one slot.
- **Small samples.** Many figures here come from a few runs of one model on one laptop.
