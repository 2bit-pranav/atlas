# server/ — the HTTP API

FastAPI. It owns runs (one at a time, outliving the browser), the event
stream, and the routes. Everything else is imported from `agent/`.

```
app.py            create_app: middleware, lifespan, each area's routes registered, ChatError -> 404/409/422
backend.py        Backend: settings, chat store, runs, MCP, settings saves; the run body (build, stream,
                  record); turn_view
schemas.py        request bodies (Pydantic)
run/              run.py: Run (event buffer, approvals) and RunManager (one slot, cancel);
                  events.py: Strands stream events -> flat API events (from_strands);
                  transcript.py: events folded into a turn's display parts (mirrored in the client);
                  prompt.py: attachments, @ mentions, links, media for the model
workspace.py      what a run created or changed
routes/           one module per area, each with register(api, backend): chats, files, turns, runs
                  (+ health, replay), settings (+ models, restart), integrations (skills,
                  MCP), web_ui (the built web UI). HTTP only: the work is in Backend and agent.chats
security.py       the request guard: Host, Origin
main.py           ASGI entry: `uvicorn server.main:app` (never with --reload)
```

Routes are closures over the backend. Chat operations (send, retry, edit,
switch, delete, export, import) are `agent.chats.Chats`; a `ChatError` becomes
the HTTP status.

## Runs

A run is an asyncio task plus an in-memory event buffer.

- The agent is built in a worker thread (`asyncio.to_thread`): building
  restores a snapshot from disk, and doing that on the event loop stalled
  every open stream.
- Closing the browser does not touch a run. A reopened client sends the first
  sequence number it has not seen and gets everything from there, then live
  events — no gaps, no duplicates.
- One run at a time; a second start is a 409, checked *before* the tree is
  changed so a refused send leaves nothing behind.
- When a run ends, its folded transcript and stats are written to the turn
  (`render_json`, `stats_json`, which holds the run's id and each model call's
  own numbers). A backend crash leaves the turn `interrupted`; at the next start
  it is shown from its trace, and retry runs it again.
- **Every run has a trace** (`agent/chats/trace.py`): one JSON line per record
  in `<data>/traces/<chat>/<turn>-<run>.jsonl`, flushed as it happens. Every run
  event, the exact body of every model request, every response (text, reasoning,
  tool calls, finish reason, llama's own `timings`), every policy decision that
  rewrote, asked or refused, with the answer. Never a header, so never the key.
  Deleted with the chat, and after 14 days. `atlas trace` reads it; `atlas
  replay RUN --call N` sends a call's saved request again through
  `POST /runs/{run}/replay` (the key lives only here).

## Events (`GET /api/runs/{id}/events?after=N`)

Server-sent events, each `{"seq": n, "type": ...}`:

| type | fields | meaning |
|---|---|---|
| `run_started` | `chat_id`, `turn_id` | the agent is built |
| `call_start` | | a model call begins (marks where a retried call is cut back to) |
| `model_retry` | `reason`, `attempt`, `of` | the last model call is discarded and repeated |
| `resumed` | `reason` | the done check, the provenance rail or failure recovery sent the turn back once |
| `tainted` | | outside content entered the chat: from now on risky actions ask |
| `notice` | `level`, `text` | something wrong with the answer: `error` when a limit ended the turn, `warning` for instructions found in a source or figures with no source |
| `trim` | `state` (`start`, `done`), `before`, `after`, `shortened` | older tool results are being cut to make room; in % of the window. A toast, never a part of the answer |
| `thinking_delta` | `text` | reasoning |
| `text_delta` | `text` | answer text |
| `tool_start` | `id`, `name`, `args`, `at` (epoch ms) | a tool call |
| `tool_args_delta` | `id`, `name`, `args` | arguments still arriving |
| `tool_end` | `id`, `name`, `status`, `text`, `at` | the result; the stored part gets `ms`, how long the call took |
| `approval_request` | `id`, `kind` (`access`, `tool`, `page`), `command`, `folder?`, `access?` (`read`/`write`), `chat` (Allow for this chat offered), `timeout`, `expires_at` | the tool policy needs the user's answer; the run waits |
| `approval_result` | `id`, `decision` (`allowed`, `allowed_chat`, `denied`, `expired`) | the answer, or the timeout |
| `stats` | `context_used`, `context_size`, `prompt_tokens`, `completion_tokens`, `tokens_per_second`, `prompt_per_second`, `model_calls`, `duration_ms` | at most 4/s while generating, and once at the end |
| `done` / `error` | `status`, `message` | always last |

Strands reports each reasoning token twice (a raw event and a normalised
one); `run/events.py` translates only the raw one. Translating both is what put
"TheThe user user" on screen.

## Routes (all under `/api`)

| Route | |
|---|---|
| `GET /health` | `active_run` with its chat title and tokens/s (the start screen's run line) |
| `GET /chats`, `POST /chats` | list (each with its newest turn's `last_status`), create |
| `GET /files/recent` | files runs made lately, across chats, still on disk; inputs a run downloaded to read are left out |
| `GET /chats/{id}` | the visible path: each turn with `render`, `stats`, `version`, `versions`, and the active run |
| `PATCH /chats/{id}` | rename |
| `DELETE /chats/{id}` | the chat, its snapshots, its files, and parsed documents no other chat owns |
| `GET /chats/{id}/export`, `POST /chats/import` | a chat with every version and its Strands snapshots; an import can be continued |
| `POST /chats/{id}/files`, `GET /chats/{id}/files/{path}` | upload into the chat's workspace (a pdf/docx/xlsx is queued for ingest); a file as a download (raster images inline), a folder of the workspace as one zip |
| `GET /chats/{id}/ingest?names=a.pdf,b.docx` | how far each attachment's parsing has got: `{name: {status, done, total}}` (the composer's chips) |
| `GET /chats/{id}/files` | every file in the workspace, newest first. Outlives edits |
| `POST /runs/{run}/replay?call=N` | a run's model call N sent again as saved; then and now (`atlas replay`). 409 during a run |
| `DELETE /chats/{id}/files/{path}` | remove an upload before it is sent |
| `POST /chats/{id}/turns` | send `{text, files, refs, thinking}` → `{run, chat}` |
| `POST /turns/{id}/retry` | last turn only → `{run, chat}` |
| `POST /turns/{id}/edit` | `{text, files?, thinking}`, destructive → `{run, chat}` |
| `POST /turns/{id}/select` | `{delta}` → the chat view |
| `GET /runs/{id}`, `GET /runs/{id}/events`, `POST /runs/{id}/cancel` | |
| `POST /runs/{id}/approvals/{approval_id}` | `{allow, scope}`: answer an approval request; `scope: "chat"` counts only where the card offered it |
| `GET /memories`, `DELETE /memories/{id}` | what chats saved with `remember`, newest first, with the chat's title; delete one |
| `GET /models` | the models in the models folder, which one is running, which is selected |
| `POST /restart`, `GET /restart` | ask `atlas start` to restart llama-server and the backend; how the last restart went |
| `GET /settings`, `PUT /settings` | flat dotted keys; any key can be written (RESTART keys are saved, applied at the next start) |
| `PUT /settings/exa-key` | `{key}`: the Exa key for web search (empty clears it). Write-only; `GET /settings` says only `web.exa_key_set` |
| `GET /skills`, `POST /skills/install`, `POST /skills/upload`, `PUT /skills/{folder}`, `DELETE /skills/{folder}`, `POST /skills/{folder}/requirements` | |
| `GET /mcp`, `POST /mcp`, `DELETE /mcp/{name}`, `PUT /mcp/{name}`, `POST /mcp/{name}/reconnect`, `PUT /mcp/{name}/tools/{tool}`, `GET /mcp/registry?q=` | a tool's `{mode}` is `on`, `ask` (approve each call) or `off` |

Send, retry and edit return the updated chat view with the run, so the client
replaces the old answer at once instead of waiting for the run to finish.

What the model is told, built per run and never stored as `user_text`:

- **Attachments** (`run/prompt.py`, `_agent_text`): names and paths in the `C:/Users/...` form.
  Images and audio are sent as content blocks after the text instead, so a
  voice recording with an empty prompt is a complete message.
- **Passages** (`refs`, on older turns only), with their file's path.
- **@ mentions** (`_mention_guidance`): `@name` in the text that matches a
  skill, tool or MCP server becomes an explicit instruction. Resolved at run
  time, so a retry or an edit gets the same one; unknown names are ignored.

Each run also records the files it created or changed in the workspace
(`stats.files`), for the download chips.

## Who may call (`security.py`)

Every request: the Host must be 127.0.0.1 or localhost (no DNS rebinding);
an Origin must be the web UI's own (the backend's port, or Vite's with `--dev`);
other sites and browser extensions get 403. A request without an Origin that a browser
marks `cross-site`, or `none` on a fetch (what Edge sends for an extension's GET), is
refused too. Local programs send no fetch metadata and pass; so does an address typed
in the address bar.

## The web UI

The backend serves the built UI (`client/dist`) at `/`, with `index.html`
for any page route, so `atlas start` needs no Vite. The build is looked up per
request. `--dev` runs Vite on its own port instead, proxying `/api` here.

## Non-Obvious Invariants & Footguns

- **Check the run slot before changing the tree.** Send, retry and edit call
  `ensure_run_slot()` before inserting a turn; a refused send that inserted first
  left a phantom `running` leaf.
- **Only a completed turn can be continued.** A cancelled or failed turn has no
  snapshot; sending under it is a 409. Retry or edit it instead.
- **`render_json` is for people only.** It is never given back to the model:
  Strands' snapshot is the history. Changing what the UI shows changes nothing
  the model sees, and the other way round.
- **A tool result's input fence is the model's, not the person's.**
  `run/events._result_text` strips `<untrusted ...>` before a result reaches the UI or
  the stored render. A new path that shows tool results must strip it too.
- **The trace never holds a header.** The llama key is only in the backend's
  environment; `atlas replay` goes through `POST /runs/{run}/replay` for that
  reason. Do not log request headers anywhere.
- **A settings write to `access.*` wakes the folder index**
  (`Backend.save_settings` calls `index.wake()`), so new folders are searchable at once.
- `created_at` is epoch **milliseconds**; `?after=` is the first sequence number
  the client has **not** seen.
- **Never `uvicorn --reload` on Windows.** Its worker's event loop cannot start
  subprocesses, so every subprocess fails with an empty error. The backend logs
  an error at startup if it finds itself on that loop.
- **One SQLite connection, WAL, closed on shutdown.** A surviving backend held
  `atlas.db` open, and deleting it failed with `EBUSY`.
