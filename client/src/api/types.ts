/**
 * The API contract, transcribed from `server/app.py` and `server/extensions.py`.
 *
 * One file, so a backend change breaks in one place. Two footguns worth
 * remembering: `created_at` is already epoch *milliseconds*, and `?after=` on
 * the event stream is the first sequence number the client has NOT seen.
 */

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message)
  }
}

export type TurnStatus = "running" | "completed" | "failed" | "cancelled" | "interrupted"

export interface ChatFile {
  name: string
  path: string
  size: number
  type: string
}

/** How far an attachment's parsing has got (GET /chats/{id}/ingest). Pages count a PDF's. */
export interface IngestStatus {
  status: "queued" | "reading" | "ready" | "failed"
  done: number
  total: number
}

export interface ChatSummary {
  id: string
  title: string
  created_at: number
  updated_at: number
  /** `extension`: started in the browser side panel, about `page_url`. */
  source?: "web" | "extension"
  page_url?: string
  page_title?: string
  /** Outside content (a web page, a fetch, an untrusted MCP server) has entered the chat. */
  tainted?: number | boolean
  /** Its newest turn's status: the chat list's dot. */
  last_status?: TurnStatus | null
}

export type Part =
  | { kind: "text"; text: string }
  | { kind: "reasoning"; text: string }
  /** An answer the model gave before it was sent back to work after a failure. */
  | { kind: "superseded"; text: string }
  /** A guardrail's note for the user (instructions found in a source, figures with no source). */
  | { kind: "notice"; level?: "info" | "warning"; text: string }
  | {
      kind: "tool"
      id: string
      name: string
      args: unknown
      status: "running" | "success" | "error"
      text: string
      /** Epoch ms the call began, and how long it took (runs since 2026-11-06). */
      started?: number
      ms?: number
    }
  | {
      /** The agent is waiting for the user to allow or deny something. */
      kind: "approval"
      id: string
      /** What is asked: a file outside the allowed places, an MCP tool marked "ask", or anything after outside content. */
      request?: "access" | "tool" | "page"
      folder?: string | null
      /** For a folder request: what Allow grants, reading only or also changing. */
      access?: "read" | "write" | null
      /** Whether "Allow for this chat" (the whole chat) is offered (never after outside content, for a delete or a command). */
      chat?: boolean
      command: string
      status: "pending" | "allowed" | "allowed_chat" | "denied" | "expired"
      expires_at: number
    }

/** A passage attached to a question (from the former preview panel; kept so older chats show it). */
export interface Ref {
  file: string
  path: string | null
  quote: string
}

/** A file a run made, for the home page's "Recently made" (GET /files/recent). */
export interface RecentOutput {
  chat_id: string
  chat_title: string
  name: string
  size: number
  change: "created" | "modified"
  created_at: number
}

/** A file the run created or changed, for the download chips. */
export interface ChangedFile {
  name: string
  size: number
  change: "created" | "modified"
  /** Why the document does not open (a .xlsx holding CSV text): not offered as done. */
  broken?: string
}

export interface WorkspaceFile {
  name: string
  size: number
  modified: number
  type: string
}

export interface TurnStats {
  model?: string
  files?: ChangedFile[]
  context_size?: number
  context_used?: number
  prompt_tokens?: number
  completion_tokens?: number
  tokens_per_second?: number
  prompt_per_second?: number
  model_calls?: number
  duration_ms?: number
  /** The run that wrote this turn: its trace is `atlas trace <run_id>`. */
  run_id?: string
  /** Each model call's own numbers (the fields above are the last call's). */
  calls?: { prompt_fresh: number; prompt_cached: number; completion: number; prompt_ms: number; generation_ms: number }[]
}

export interface Turn {
  id: string
  parent_id: string | null
  user_text: string
  files: ChatFile[]
  refs: Ref[]
  status: TurnStatus
  created_at: number
  render: Part[]
  stats: TurnStats | null
  error: string | null
  version: number
  versions: string[]
}

export interface RunRef {
  id: string
  chat_id: string
  turn_id: string
  status: string
}

export interface ChatView extends ChatSummary {
  turns: Turn[]
  active_run: RunRef | null
}

export interface StartedRun {
  run: RunRef
  chat: ChatView
}

export type RunEvent = { seq: number } & (
  | { type: "run_started"; chat_id: string; turn_id: string }
  | { type: "call_start" }
  | { type: "model_retry"; reason: string; attempt: number; of: number }
  | { type: "resumed"; reason: string }
  | { type: "notice"; level: "info" | "warning"; text: string }
  | { type: "thinking_delta"; text: string }
  | { type: "text_delta"; text: string }
  | { type: "tool_start"; id: string; name: string; args: unknown; at?: number }
  | { type: "tool_args_delta"; id: string; name: string | null; args: unknown }
  | { type: "tool_end"; id: string; name: string; status: string; text: string; at?: number }
  | { type: "approval_request"; id: string; kind: "access" | "tool" | "page"; command: string; folder?: string; access?: "read" | "write";
      chat?: boolean; timeout: number; expires_at: number }
  | { type: "approval_result"; id: string; decision: "allowed" | "allowed_chat" | "denied" | "expired" }
  | { type: "tainted" }
  /** The backend asks the client to do something (the extension: a page operation). */
  | { type: "client_call"; id: string; op: string; args: Record<string, unknown> }
  | ({ type: "stats" } & TurnStats)
  | { type: "done"; status: TurnStatus }
  | { type: "error"; status: TurnStatus; message: string | null }
)

// --------------------------------------------------------------- settings --

export type Tier = "live" | "restart"

/** Something a skill needs installed, and whether it is. */
export interface Requirement {
  manager: "pip" | "npm"
  package: string
  /** env: Atlas's Python; global: npm -g; skill: the skill's own node_modules. */
  scope: "env" | "global" | "skill"
  installed: boolean
}

export interface Skill {
  name: string
  description: string
  error: string | null
  folder: string
  path: string
  enabled: boolean
  scripts: string[]
  requirements: Requirement[]
  bytes: number
  tokens: number
  bundled: boolean
  origin: { type: string; source?: string; command?: string; installed_at?: number } | null
}

export type ToolMode = "on" | "ask" | "off"

export interface McpTool {
  name: string
  agent_name: string
  description: string
  enabled: boolean
  /** "ask": the user approves each call. */
  mode: ToolMode
  tokens: number
}

export interface McpServer {
  name: string
  config: Record<string, unknown>
  transport: "local" | "remote"
  status: "connected" | "connecting" | "failed" | "stopped" | "disabled"
  error: string | null
  enabled: boolean
  /** Its arguments hold {atlas:folders}, filled with the allowed folders. */
  uses_folders: boolean
  tools: McpTool[]
  tokens: number
}

export interface RegistryOption {
  kind: string
  local: boolean
  config: Record<string, unknown>
  env: { name: string; description?: string; isRequired?: boolean; isSecret?: boolean }[]
}

export interface RegistryServer {
  name: string
  title: string
  description: string
  version: string | null
  repository: string | null
  options: RegistryOption[]
}

/** A model in the models folder (one subfolder each). */
export interface ModelCaps {
  vision: boolean | null
  audio: boolean | null
  thinking: boolean | null
  /** The longest context the model was trained for. */
  context: number | null
}

export interface LocalModel {
  name: string
  file: string
  mmproj: string | null
  bytes: number
  caps: ModelCaps
}

export interface ModelList {
  models: LocalModel[]
  /** The model llama-server was started with. */
  loaded: string
  /** The model in settings.json; differs from `loaded` until a restart. */
  selected: string
}

/** How the last restart ("Restart now" in Settings) went. */
export interface RestartStatus {
  /** False when Atlas was not started by `atlas start` and cannot restart itself. */
  available: boolean
  state?: "restarting" | "ready" | "failed"
  at?: number
  model?: string
  error?: string | null
}

export interface SettingsView {
  values: Record<string, unknown>
  tiers: Record<string, Tier>
  pending_restart: Record<string, unknown>
  tools: { atlas_tools: string[] }
  skills: Skill[]
  mcp: McpServer[]
  paths: { root: string; data: string }
  /** What the loaded model takes in, from llama-server's /props. */
  modalities: { vision?: boolean; audio?: boolean }
  /** What the running model can do, read from its files (null: unknown). */
  model?: ModelCaps
  /** Whether an Exa key is set; the key itself never leaves the backend. */
  web?: { exa_key_set: boolean }
}

export interface SkillInstallResult {
  installed: { name: string; folder: string }[]
  choices: { name: string; folder: string; description: string }[]
  skills: Skill[]
}

/** Something the user asked Atlas to remember, and the chat that saved it (GET /memories). */
export interface SavedMemory {
  id: number
  text: string
  chat_id: string
  chat_title: string
  /** The memory this one updated, if any. */
  replaces: number | null
  created_at: number
}
