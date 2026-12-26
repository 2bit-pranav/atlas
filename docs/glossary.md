# Glossary

One word per idea, used the same way in code, API, UI and docs. When a new idea
gets a name, add it here.

| Word | Means | Not |
|---|---|---|
| **chat** | one conversation, with its tree of turns | task, conversation, session |
| **turn** | one question and its answer | message (UI copy may say "message") |
| **run** | one execution of a turn: the agent working until it answers, fails or is stopped | task, call |
| **version** | one of a turn's alternatives, made by retry or edit | sibling |
| **workspace** | the chat's own folder, where new files land | chat dir, chat folder |
| **attachment** | a file the user sent with a turn | upload, staged file |
| **output** | a file a run made | produced, changed file |
| **approval** | the card asking the user to allow or deny a tool call | answer, ask card |
| **mode** | how much Atlas may do without asking: `look`, `ask` or `work` | |
| **zone** | where a path is: workspace, allowed folder, attachment, elsewhere | |
| **floor** | what is refused in every mode: Atlas's own files and other chats | |
| **policy** | the checks before a tool call runs, in one order (`ToolPolicy`) | gate |
| **effects** | what a tool call touches: each path, read/create/change/delete there, and whether it is an attachment | |
| **outside content** | text from the web, a page or a downloaded document; the model must not follow it | untrusted, external |
| **source** | a web page a search or read returned, with one number per chat; answers cite it as `[3]` | reference, citation link |
| **taint** | a chat's mark that outside content has entered it; changes outside the workspace then ask | |
| **provenance** | the rule that every figure in a written file appears in what was read | |
| **memory** | something the user asked Atlas to remember, saved by a turn and seen where that turn stands | |
| **snapshot** | the saved Strands agent state after a turn, used to resume or branch | session |
| **recovery** | what Atlas does by itself when a model call or tool fails | resilience (`retry` is the user's button) |
| **compaction** | older tool results cut to the lines that matter when the window is nearly full (`trim` in code and settings) | summarising |
| **document** | a PDF, Word or Excel file | (`file` is anything) |
| **ingest** | parsing an attachment or folder file into searchable blocks | |
| **search by meaning** | finding a passage or picture close to the question though it shares no word with it; beside search by words | semantic search, embedding search, RAG |
| **skill** | a bundled or installed folder with SKILL.md and scripts, run by `run_skill` | |
