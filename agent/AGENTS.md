# agent/ — the agent library

Everything that decides what the model is given, what it may do, and how a
conversation is stored. The server imports this; this never imports the server.
How a turn flows through it end to end is in [docs/architecture.md](../docs/architecture.md);
why, in [docs/decisions.md](../docs/decisions.md).

```
agent/
  config/       settings.py      settings.json schema (strict); each section's RESTART keys, TIERS derived
                dirs.py          every path, anchored to the app root; generated state in .data/
                secrets.py       credentials hidden in logs and tool output
  model/        llamacpp.py      LlamaServerModel: streaming, thinking flag, reasoning, timings
                build.py         the model for a turn: sampling, a retry's widening
                local.py         llama-server: its per-launch key, the models folder, capabilities
                call.py          ModelCall: one schema-constrained question asked by code
                gguf.py          what a model can do, from its GGUF headers (capped reads)
  prompt/       system.py        the system prompt: date, folders, tool sources, the fence's meaning
                notes.py         notes for the model only: the clock, a retry's hint
  harness/      build.py         build_agent(): the one place that calls create_harness; hook order;
                                 MEMORY_OFF; restoring a snapshot
                trim.py          ContextTrimmer: older tool results cut to their picked lines near the window
                pick.py          which lines stay: the model gives numbers, code copies; by words without it
  safety/       policy.py        ToolPolicy: every check before a tool runs, in one order; Approver
                effects.py       what a call touches (path, action, attached?): read by floor and grid
                permissions.py   PERMISSIONS: (mode, zone, action) -> run / ask / refuse
                floor.py         AtlasFiles: Atlas's own files, refused to every tool
                scope.py         the workspace, folders, uploads; place / place_new / locate
                taint.py         Taint: one per run, set by outside content, read by the checks
                fence.py         InputFence (untrusted text fenced); instruction detection
                provenance.py    ProvenanceCheck: every typed figure needs a source
                limits.py        RunLimits: model calls, minutes, repeats (also charged by ModelCall)
  recovery/     model_retry.py   LocalModelRetry: transport errors, 5xx, empty responses; fixed delay
                tool_failures.py ToolFailures: crashes, non-zero exits, resume after giving up
                done_check.py    DoneCheck: a broken or missing file, an announced step, a half-read summary
  tools/        context.py       ToolContext: what one turn's tools share (scope, store, budget, taint...)
                registry.py      which of Atlas's tools are on (ATLAS_TOOLS order is fixed)
                reading/         read_file: read_file.py routes by type; pdf, word, excel, text, image
                                 readers; fields.py (one checked question per file); compare.py (against)
                writing/         create_file: markdown.py parses, references.py fills {{...}},
                                 docx/pdf/xlsx write, base.py atomic. No tool changes a file that exists
                run_skill.py     run_skill: a skill's script as an argv list, no secrets in its env
                files.py         delete_file (Recycle Bin), copy_file, move_file (never over a file)
                find.py          find_files (name, folder, content via the store), list_folder
                web.py           web_search, read_url through Exa (WEB_TOOLS)
                citations.py     the links of the web sources a text cites as [3], added by code
                maths/           calculate, dates: an allow-list evaluator, Decimal
                result.py        the one shape of a tool failure
  chats/        chats.py         Chats: send, retry, edit, switch, delete, export, import (ChatError)
                store.py         ChatStore: the chat tree and display transcripts (SQLite)
                snapshots.py     Snapshots: Strands' session snapshots per chat
                trace.py         a run's trace on disk, written as it happens
                memory.py        Memory: what the user asked to remember, seen where its turn stands;
                                 the `remember` tool; shown with each message, never stored in history
  ingest/       store.py         IngestStore: SQLite + FTS5 blocks, one worker, per-chat ownership
                parse.py         pdf/xlsx into addressable blocks; ocr.py: RapidOCR
                word_blocks.py   Word into blocks: plain `text`, and `md` with what Markdown can say of its looks
                pdf_tables.py    a PDF page as text and its ruled tables, rebuilt from the drawn lines
                meaning.py       Meaning: vectors of blocks, pictures and text files; `fuse` adds words
                                 and meaning. embed.py: the model (optional, `python -m agent.ingest.embed`)
                folders.py       FolderIndex: the allowed folders kept in the store, text layer only
  mcp/          pool.py          McpPool: connections, per-tool switches, trust; registry.py, secrets.py
  skills/       catalog.py       SkillCatalog; installer.py, requirements.py (installed from the Skills page)
  windows/      paths.py         path forms: C:/... for the model and Python, /c/... still accepted
  cli/          main.py, commands.py (atlas start|stop|status|logs|settings), tracing.py (trace, replay),
                launcher/ (supervisor, services, logs), procs.py, ports.py, launched.py, views/
```

## Settings

`settings.json` is validated by `Settings` with `extra="forbid"`: a typo or a
removed key is an error naming the key, not a silent no-op. When a key is
removed, the settings files are edited to match; there is no migration code.
Every key is in `TIERS`, derived from each section's `RESTART`:

- **LIVE**: read when the next turn's agent is built (a new agent every turn).
- **RESTART**: baked into llama-server or the process (model, ports, paths,
  context size). Saved to the file at once, applied at the next `atlas start`.

A new key goes into `settings.py` (in its section's `RESTART` if it needs a
restart), then is read in exactly one place. The UI shows unknown keys under Storage → Other; to place one, add it to
`client/src/features/settings/schema.ts`.

## The chat tree (`chats/chats.py`, stored by `chats/store.py`)

| Action | Rule |
|---|---|
| Send | Under the selected leaf, which must be `completed`. |
| Retry | Last turn only: a sibling from the same restore point, earlier answers quoted, sampling widened. Nothing deleted. |
| Edit | Any turn: it, its versions and everything below are deleted (rows and snapshots), never the files they made. |
| `<` `>` | Select another version; each keeps its own follow-ups. No snapshot read. |
| Cancel | Partial render kept, no snapshot. |
| Crash | `running` turns become `interrupted` at the next start, shown from their trace. |

## Tools and skills

Tool names are `<verb>_<scope>`: `*_file` works on any format and every one is offered from
the start (`read_file`, `create_file`, `copy_file`, ...). No `skills` call is needed
to read or create a document, and no tool changes one that exists. Atlas's tools are switched
one by one in `tools.atlas`; the harness's own built-in tools are all off. Skill scripts run
through `run_skill`, never a shell. Each tool gets the turn's `ToolContext`, not loose arguments.

## Non-Obvious Invariants & Footguns

**The model and the harness**
- **The harness's memory needs all four switches off** (`harness/build.py`, `MEMORY_OFF`): `memory`,
  `context_manager`, `background_tasks`, `builtin_plugins=[]`. Any one left on
  brings a tool or a cross-branch leak back. `test_harness_contract.py` checks it.
  Atlas's own memory (`chats/memory.py`) is a plugin beside them: a memory is seen only
  where the turn that saved it still stands, and a tainted chat saves none.
- **Never write `snapshot_latest`** (`save_latest_on="trigger"`): Strands restores
  it automatically, so a first message would start with another conversation.
- **Set the system prompt again after every restore**; the snapshot's stored prompt
  wins otherwise. It is Atlas's whole prompt (`prompt/system.py`), not the harness's.
- **A rule is said once**, in the system prompt or in a tool's description: both are
  paid for on every call.
- **The prompt prefix must stay stable within a day** for llama.cpp's cache: no
  time of day, chat id or workspace path in the system prompt; tools always
  registered in the same order (`ATLAS_TOOLS`).
- **Pass the current turn's reasoning back** (`reasoning_content`); stripping it
  made the model lose its plan after every tool call. Read reasoning from the raw
  stream event only: it arrives twice.
- **`enable_thinking` must be sent on every request**; llama-server defaults to on.
- **`callback_handler=None`**: Strands' printer failed runs on a cp1252 console.

**Tools for a 2B model**
- **No dictionary argument with free keys**: Gemma's string marks (`<|"|>`) stay on the
  keys. Use strings and lists of strings (`read_file(fields=[...])`).
- **A tool that takes many files is called once per file as often as once for all**:
  the result must be the same either way (one output folder per turn, not per call).
- **No near-twins.** Two tools that could both do a job are a choice the model gets wrong
  (five readers, `write` beside `create_document`). A new capability is an argument of the
  tool that already does that verb, or a tool whose name says its one scope.
- **Every read result says what the file holds and what it did not show.** `read_file`
  puts the file's map first (once a turn; the trimmer keeps it in a stub), and each
  reader's head says what is still unread and the exact `read_file(...)` call for it (`base.unread`).
- **A result says what happened, then one next step, as statements.** A success holds no way to redo it
  and no word of an error: read as a failure, finished work is done twice. "Do not" is for safety only
  (orders inside a file, a call the user declined).
- **What a reader prints can be copied into a new document as it is.** It is Markdown, with addresses at
  the end of a line; `writing/markdown.tidy` takes them out. A new kind of block needs a case in
  `tests/test_converter.py`.

**Hooks**
- **Order matters, and after-hooks run in reverse.** `InputFence` is registered
  first (the list in `harness/build.py` gives each one's reason) so it wraps results last (the done check reads raw results); `ProvenanceCheck` sits
  before `DoneCheck` so it runs after it and never sends a turn back twice.
- **A tool failure must be an error result** (`{"status": "error", ...}`); text
  saying "Error" is a success to Strands, and recovery never sees it.
- **Each send-back is once per turn.** A new reason to resume goes into an
  existing check, not a second resume.

**Files and documents**
- **Never replace a file.** `create_file`, the pipelines, `copy_file`,
  `move_file` and skill outputs take a free name; only a draft the same turn
  made may be made again (`writing/create_file._free`).
- **A new file named bare lands in the workspace** (`Scope.place_new`), even when a
  file of that name exists in an allowed folder; reads still find it there
  (`Scope.place`). The tools and the policy must use the same one for the same call;
  a copy or move destination uses `Scope.place_target` (an existing folder, else `place_new`),
  and `run_skill`'s arguments `place_new` (its tool and `effects` alike).
- **Every binary document is written atomically and reopened before it is moved
  into place** (`writing/base._atomic`); a failure leaves the old file.
- **pypdfium belongs to the ingest worker's thread.** Anything else that opens a PDF
  uses PyMuPDF: two threads in pypdfium is an access violation that poisons the process.
- **DuckDB is sealed** (`_seal`) after loading a sheet or CSV: its own readers
  could open any file on the disk.
- **The model never sees the workspace path**; workspace files are named bare and
  `$ATLAS_WORKSPACE` names the folder. A garbled chat id once landed in another
  chat's folder.
- **Paths for the model are `C:/Users/...`**: forward slashes, so no backslash
  escapes; `/c/Users/...` typed by the model is still read (`windows/paths.py`).

**Safety**
- **Every path a call touches must reach the policy**: a new tool that reads or
  writes a file adds itself to `effects.TOOL_ACTIONS`, or the floor and the
  permission grid never see it.
- **A new tool's result is fenced by default** (`fence.OWN_WORDS` lists the
  exceptions, which must be Atlas's own words, never outside text).
- **Atlas's data folder and other chats are refused to every tool**, reads
  included, whatever the mode or grants.

**Windows**
- **The venv's `Scripts` goes first on PATH** for every subprocess, or a bare
  `python` is the system's and the model `pip install`s into user site-packages.
- **Stop must kill the process tree** (`taskkill /T`): killing only the parent
  leaves the processes it started running.
- **A busy port reports `WinError 10013`**, which reads like a permissions error.
- **Port sweeps only touch processes this launch started**, and only ones that
  look like that service.
