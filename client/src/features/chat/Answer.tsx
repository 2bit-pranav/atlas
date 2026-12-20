import { useContext, useState } from "react"
import { ChevronLeft, ChevronRight, RefreshCw } from "lucide-react"
import { atlas, useAtlas } from "@/state/store"
import { usePrefs } from "@/state/prefs"
import type { Part, Turn, TurnStats } from "@/api/types"
import { answerText } from "@/state/transcript"
import { cn } from "@/lib/cn"
import { Markdown } from "@/features/chat/Markdown"
import { ToolGroup } from "@/features/chat/ToolCalls"
import { OutputFiles } from "@/features/chat/OutputFiles"
import { PanelAnswer } from "@/features/chat/PanelAnswer"
import { groupParts } from "@/features/chat/groupParts"
import { AnswerExtras } from "@/state/slots"
import { Reasoning } from "@/features/chat/Reasoning"
import { ApprovalCard } from "@/features/chat/ApprovalCard"
import { MemoryNote } from "@/features/chat/MemoryNote"
import { GuardNote } from "@/features/chat/GuardNote"
import { RunStats } from "@/features/chat/RunStats"
import { Action, CopyButton } from "@/features/chat/MessageActions"
import { PanelLayout, AppLayout } from "@/features/chat/layout"

/** An answer given up on after a failure, before Atlas sent the model back to work. */
function Superseded({ text }: { text: string }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="my-2">
      <button type="button" onClick={() => setOpen(!open)}
              className="flex items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground">
        <ChevronRight className={cn("h-3 w-3 transition-transform", open && "rotate-90")} />
        Earlier attempt, replaced after a tool failed and the model tried again
      </button>
      {open && <div className="mt-1 border-l pl-3 text-sm text-muted-foreground line-through decoration-muted-foreground/40"><Markdown text={text} /></div>}
    </div>
  )
}

// ------------------------------------------------------------- assistant --

export function Answer({ turn, chatId, parts, stats, running, isLast }: {
  turn: Turn; chatId: string; parts: Part[]; stats: TurnStats | null; running: boolean; isLast: boolean
}) {
  const prefs = usePrefs()
  const busy = useAtlas((s) => s.run !== null)
  const currentModel = useAtlas((s) => String(s.settings?.values["model.name"] ?? ""))
  // The model that wrote this version, falling back to the current one for
  // turns recorded before models were stored.
  const modelName = stats?.model ?? currentModel
  const empty = parts.length === 0
  const lastIndex = parts.length - 1
  const extras = useContext(AnswerExtras)
  // In the app layout the work panel shows these on wide screens; narrow screens keep them inline.
  const inPanel = useContext(AppLayout) ? "lg:hidden" : undefined
  // The browser extension's side panel has its own, compact answer.
  if (useContext(PanelLayout)) return <PanelAnswer turn={turn} chatId={chatId} parts={parts} stats={stats} running={running} isLast={isLast} />

  return (
    <div className={cn("w-full text-[15px] leading-[1.875rem]", inPanel ? "mt-5 border-t pt-4" : "mt-6")}>
      {inPanel && <h4 className="mb-1 font-display text-[13px] font-semibold leading-6">Atlas</h4>}
      {running && empty && <span className="shimmer-text text-sm">{inPanel ? "Getting started…" : "Processing..."}</span>}

      {groupParts(parts, inPanel !== undefined).map((item) => {
        if ("reasoning" in item)
          return <Reasoning key={item.index} text={item.reasoning} streaming={running && item.last === lastIndex}
                            interrupted={!running && turn.status !== "completed"} defaultOpen={prefs.expandReasoning} />
        if ("memory" in item)
          return <MemoryNote key={item.memory.id || item.index} part={item.memory} />
        if ("tools" in item)
          return <div key={item.tools[0].id || item.index} className={inPanel}><ToolGroup parts={item.tools} defaultOpen={prefs.expandTools} /></div>
        const { part, index: i } = item
        if (part.kind === "reasoning")
          return <Reasoning key={i} text={part.text} streaming={running && i === lastIndex}
                            interrupted={!running && turn.status !== "completed"} defaultOpen={prefs.expandReasoning} />
        if (part.kind === "approval")
          return <div key={part.id} className={inPanel}><ApprovalCard part={part} live={running} /></div>
        if (part.kind === "superseded")
          return <Superseded key={i} text={part.text} />
        if (part.kind === "notice")
          return <GuardNote key={i} text={part.text} />   // always in the answer: the work panel does not show notices
        return <Markdown key={i} text={part.text} />
      })}

      {!running && turn.status !== "completed" && (
        <p className={cn("mt-3 text-xs italic", turn.status === "failed" ? "text-destructive" : "text-muted-foreground")}>
          {turn.status === "cancelled" ? "Stopped." :
           turn.status === "interrupted" ? "Interrupted: the backend restarted during this answer." :
           turn.error ?? "This answer failed."}
          {isLast && " Regenerate or edit the question to continue."}
        </p>
      )}

      {!running && stats?.files && stats.files.length > 0 && <div className={inPanel}><OutputFiles files={stats.files} chatId={chatId} /></div>}

      {!running && extras && turn.status === "completed" && extras(turn, answerText(parts))}

      {!running && (
        <>
          {prefs.showStats && stats && (stats.completion_tokens ?? 0) > 0 && (
            <div className={cn("my-4 inline-flex flex-wrap items-center gap-2 text-xs text-muted-foreground", inPanel)}>
              {modelName && <span className="rounded-sm bg-muted px-1.5 py-0.5 font-medium">{modelName}</span>}
              <RunStats stats={stats} />
            </div>
          )}
          <div className="mt-2 flex h-6 items-center gap-2">
            {turn.versions.length > 1 && (
              <span className="flex items-center gap-0.5">
                <Action label="Previous version" disabled={busy || turn.version <= 0}
                        onClick={() => void atlas.selectVersion(turn.id, -1)}>
                  <ChevronLeft className="h-4 w-4" />
                </Action>
                <span className="font-mono text-xs tabular-nums text-muted-foreground">{turn.version + 1}/{turn.versions.length}</span>
                <Action label="Next version" disabled={busy || turn.version >= turn.versions.length - 1}
                        onClick={() => void atlas.selectVersion(turn.id, +1)}>
                  <ChevronRight className="h-4 w-4" />
                </Action>
              </span>
            )}
            <CopyButton text={answerText(parts)} />
            {isLast && (
              <Action label="Regenerate" disabled={busy} onClick={() => void atlas.retry(turn.id)}>
                <RefreshCw className="h-3 w-3" />
              </Action>
            )}
          </div>
        </>
      )}
    </div>
  )
}
