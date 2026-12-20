# client/ — the web UI

React 19, Vite, Tailwind 3, Radix primitives, lucide icons, react-markdown
(with GFM, KaTeX and highlight.js). No chat framework: the components are our
own, modelled on llama.cpp's web UI (`tools/ui` in the llama.cpp repository).

```
npm install
npm run dev      # http://127.0.0.1:5173, proxies /api to the backend
npm run build    # type-check and build into dist/
npm run lint     # oxlint
```

`atlas start` runs `npm run dev` with `VITE_ATLAS_BACKEND_PORT` from
`settings.json`. Only `/api` is proxied, so `/settings`, `/skills` and `/mcp`
are the app's own pages.

```
src/
  main.tsx                   entry: the router, the tooltip provider, prefs loaded first
  app/                       App.tsx (routes, sidebar, keyboard shortcuts), ChatRoute.tsx,
                             DeleteChatDialog.tsx, Sidebar.tsx, ModeCard.tsx
  api/client.ts              one function per backend route; configureApi for the extension
  api/types.ts               the API contract
  state/store.ts             the single source of truth (see below)
  state/prefs.ts             display preferences, per browser (theme, Enter sends, ...)
  state/slots.ts             slots the extension fills (AnswerExtras)
  state/transcript.ts        fold run events into parts; mirrors server/run/transcript.py
  features/home/             the web app's new chat page (Home) and the WorkPanel (progress, files,
                             sources beside the answer)
  features/chat/             ChatScreen, TurnRow, Question, Answer, ApprovalCard (approvalQuestion.ts),
                             Reasoning, RunStats, StatusPill, MessageActions, Markdown, ToolCalls,
                             OutputFiles, ContextGauge, GuardNote (instructions in a source, unsourced
                             figures), MemoryNote (Memory saved / updated); steps.ts (tool calls as plain steps), groupParts.ts,
                             layout.ts (AppLayout and PanelLayout contexts)
  features/composer/         Composer, AttachmentChip, MentionMenu; recorder.ts (record the microphone,
                             re-encode as 16 kHz mono WAV)
  features/settings/         SettingsPage, FieldRow, layout; sections/: one .ts file per page, data
                             only: a Section of groups and fields with their help (browser
                             preferences use the pref control); rows/: the components of rows
                             that are controls of their own (Theme, Export, extension status),
                             used through the custom control; schema.ts (page order),
                             controls.ts (the field types)
  features/skills/, mcp/   the Skills and MCP pages
  components/ui/             one component per file: Button, Switch, Notice, Empty, PageShell, Kbd, Tip, FileBadge
  lib/                       cn.ts, format.ts, download.ts, time.ts, shortcuts.ts (the shortcut table)
```

## The store (`state/store.ts`)

Why the UI is fast, and the rules that keep it fast:

- **Subscribe to a slice.** `useAtlas(s => s.x)` re-renders a component only
  when `x` changes. A selector must return existing objects or primitives;
  building a new object in a selector re-renders forever.
- **One update per frame.** SSE events are buffered and folded once per
  `requestAnimationFrame`.
- **Only the live turn changes identity.** Rows are `memo`ised on their turn
  object; while one answer streams, no other row renders.
- **Markdown is split into blocks**, each memoised (`Markdown.tsx`). While
  streaming, only the last block is re-parsed.
- `seq` survives reconnects: the stream resubscribes with `after=seq+1`.

Send, retry and edit get the new chat view back from the POST, so the old
answer is replaced at once. Version switching (`<` `>`) moves the counter
optimistically, then takes the server's path.

## Matching llama.cpp

Taken from llama.cpp's source, not screenshots:

- **Palette:** `index.css`. shadcn "neutral" in oklch, with llama.cpp's darker
  light-mode border and darker dark background. Tokens are "L C H" triples so
  Tailwind opacity modifiers work (`bg-muted/60`).
- **Layout** (the extension's panel layout; the web app's view below differs):
  - 48rem chat column;
  - "Hello there" greeting with the composer centred while empty.
- **Composer:** `INPUT_CLASSES`, pill radius, + menu, context gauge (20px ring,
  amber at 80%, red at 95%, details on hover), thinking switch, round send/stop
  buttons.
- **Messages:**
  - user bubble `bg-primary/5`;
  - assistant answers without a bubble;
  - always-visible action icons;
  - "Reasoning..." shimmer while streaming, collapsed until clicked (also while it streams);
  - tool calls as compact lines (status, name, what it acted on), a run of them folded
    under one summary line ("3 tool calls · read_file, create_file · 1 failed"); a click opens
    the arguments and output (`ToolCalls.tsx`);
  - stats badges ("N tokens", time, "X.XX t/s").
- **Inline edit:** the composer replaces the message in place. Escape cancels.
- **Settings search** filters every field across all sections.
- **Shortcuts:** Ctrl/⌘ + K search, B sidebar, Shift+O new chat, Shift+E rename,
  Shift+S export, Shift+D delete, Shift+↑/↓ previous/next chat, `,` settings.

Where Atlas differs on purpose:
- Branding is text, with no logo.
- The thinking control is on/off, not effort levels.
- There is no per-message delete: an edit already rewrites history from that
  point.
- Regenerate appears on the last answer only.
- Skills and MCP are full pages.

Settings are ordered by what changes results most: Agent, Access, Model;
Recovery & context, Generation, and Server & storage are under Advanced (Skills
and MCP are switched on their own pages). One bar at the bottom of every
settings page saves, then, while saved settings wait for a restart, names them
with **Restart now** until the restart has happened; the button spins while it
runs and becomes Try again if it failed. No banners. During a restart Send is
disabled and the sidebar card says "Restarting…".

Shared with the browser extension: `api.configureApi({base, token})` (the
extension's backend and pairing token), `atlas.page` and `atlas.onClientCall`
(the attached tab, and running `client_call` events there), and the
`AnswerExtras` slot under answers (`state/slots.ts`). The web UI sets none of
them. Settings > Extension (`features/settings/sections/Extension.tsx`; the old `/extension`
address, which the extension's Connect button opens, forwards there) finds the extension
once per open Atlas and connects it with `postMessage` (`atlas:hello`, `atlas:pair`; the
content script answers `atlas:here`). "Your details" is on Settings > General.

"Show advanced settings" (Settings > General, a per-browser pref) shows the Advanced
sections, the model overrides and the raw pairing token (Server & storage); it is off by default.

The tab's icon (`app/favicon.ts`) is the A mark with a dot: blue and pulsing
while a run works, amber when it needs the user, green when one finished while
the tab was in the background (until the tab is seen).

Control: Settings > Access holds the allowed folders, whether to ask outside
them, and the approval timeout. The MCP page sets each tool On / Ask / Off.
Approval cards ask in plain words ("OK to save invoices.xlsx in Reports?");
a file operation keeps its exact path under Details, while a command, an
A tool call or anything after outside content always shows what runs. A skill
card shows only its name, description, switch, token cost and script count.

## The app view (web app only)

The web app shows a chat with a work panel (`ChatScreen layout="app"`); the
extension's side panel uses `layout="panel"`.

- **Home:** "What should Atlas do?", the composer, starters that prefill it
  (`atlas.prefillComposer`), "Recently made" (`GET /api/files/recent`, files runs
  made, never the inputs they downloaded) and the folders Atlas may use.
- **A chat:** the conversation on the left; on wide screens (`lg`) a work
  panel on the right with what needs the user, the steps, the files made and
  read, the web sources, and with Details on (a per-browser pref) the tool
  calls, every file read and the run's stats. On narrow screens the panel is
  hidden and tool lines, approvals and files stay inline, as before.
- **The panel covers the whole chat:** every turn is a line with its question,
  the newest open, each expanding to its steps; Files holds the cards of what any
  turn made or changed (a file changed again shows once, newest; only a file
  downloaded in order to be read is left out); Sources collects every turn's.
- **One Reasoning per stretch of work:** between two answer texts, the
  reasoning of every model call is one block and the tool calls one group
  (`features/chat/groupParts.ts`), client-side only. The panel layout keeps each in place.
- **Steps** come from `steps.ts`: each tool has a template filled from its
  arguments and result ("Read 3 invoices", "Saved invoices.xlsx", "Did not
  delete X · You said no"), consecutive calls of one tool are one step, and
  Atlas's plumbing (loading a skill) shows only with Details. No model call.
- **The chat list** in the sidebar has a dot per chat: working, needs you,
  done, failed, stopped (`last_status` on `GET /chats`).
- **The look** is the approved mockup's: a flat 248px rail (brand, New chat, pages,
  chats with a dot and a short time, and a footer card with the model and the access mode
  (`app/ModeCard.tsx`: global, read when each message starts; switching to Work asks
  first); collapses to 48px), a top
  bar with the chat's name, the request as plain text under its status pill ("Done · 0:41"),
  the answer under a rule headed "Atlas", a squarer composer (+ and "Think first" on the
  left; the context ring, mic and Send or Start on the right), and a sidebar-tinted work
  panel whose Files and Sources fold past three items. Status colours are tokens (`run`, `ask`,
  `ok` in `index.css`), never the accent. Step times show under Details.
- **Type:** Inter for text, Poppins (`font-display`) for the app's own headings,
  both bundled from npm (`@fontsource`): no request to Google Fonts.

## Working with files

- **Download chips** under an answer list the files that turn created or
  changed, to download and open in the user's own apps. Several files in one
  folder are one chip that downloads the folder as a zip. There is no in-app
  preview (removed 2026-10-22): desktop apps view and edit documents better,
  and the extension's viewer covers PDFs. Older turns still show their quoted
  passages (`refs`), which only the preview could create.

## The composer

- **Attachment chips** show how far a document's parsing has got ("Reading 4/12
  pages", "Couldn't read"), polled from `/ingest` once a second until ready
  (`useIngest.ts`). Parsing starts at upload, so it often finishes while the
  user types.
- **`@`** opens a menu of this chat's files, then tools, skills and connected MCP
  servers (by name, not each MCP tool). Picking one inserts `@name` as text;
  the backend turns each known name into an instruction for the model (a
  file's path and how to read it, which tool or skill to use).
- **Voice**: the mic appears when the message box is empty and llama-server
  reports audio input. The recording is attached as a WAV, not transcribed.
- **Scrolling**: a new run brings its question to the top and the answer grows
  below. Following the stream is the "Auto-scroll while generating"
  preference, off by default.

Headless screenshots (`msedge --headless --screenshot`) use a virtual clock
that does not run web workers, so pdf.js never finishes there. Drive the
browser over DevTools with real waiting instead.

## Adding a setting to the UI

Add the key to `agent/config/settings.py` (and `TIERS`). It appears under
Server & storage → Other with a generic control straight away. To place it on a page
with a label, help text and a proper control, add a `Field` to that page's file in
`features/settings/sections/`. RESTART-tier keys get the "restart" badge
automatically.

## Non-Obvious Invariants & Footguns

- **`state/transcript.ts` mirrors `server/run/transcript.py`.** Both fold the same events into
  the same parts (`text`, `reasoning`, `tool`, `approval`, `superseded`, `notice`).
  A new event or part kind changes both, or a reload shows something different
  from the live stream.
- **A selector must not build a new object.** `useAtlas(s => ({...}))` re-renders
  forever. Select primitives or existing objects.
- **An image in an answer is never loaded** (`Markdown.tsx` shows its address as a
  link): a page can make the model end an answer with an image URL that carries
  chat text out. Keep it that way for any new Markdown renderer.
- **Workspace files are downloads.** Only raster images are served inline, so an
  HTML or SVG file a run made never runs on Atlas's origin.
- **The extension builds from this source.** WXT's `@` alias points at
  `client/src`, so shared components import `@/...` unchanged. A web-only
  dependency (a route, `window.location`) breaks the side panel; use the slots in
  `state/slots.ts` and `configureApi` instead.
- **Settings keys must exist in `TIERS`** (`agent/config/settings.py`) before
  a page in `features/settings/sections/` can show them; a schema key the backend does not know is a 422 on save.
- **Approval cards always show the exact text** for a command, an install, or
  anything after outside content. A friendlier summary there could hide what is
  being approved.
- **No request leaves for fonts or assets.** Fonts are bundled (`@fontsource`); do
  not add a CDN link.
