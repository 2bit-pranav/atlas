import { Layers, X } from "lucide-react"
import { atlas, useAtlas } from "@/state/store"

/** Tells the reader that older file reads were shortened to fit the context window. Stays until closed. */
export function CompactionToast() {
  const c = useAtlas((s) => s.compaction)
  const chatId = useAtlas((s) => s.chat?.id)
  const running = useAtlas((s) => s.run !== null)
  // Without an `after` it is still going on, or the run ended before it could finish.
  if (!c || c.chatId !== chatId || (c.after === null && !running)) return null
  return (
    <div role="status" className="fixed right-4 top-16 z-50 flex w-80 max-w-[calc(100vw-2rem)] items-start gap-3 rounded-lg border border-border bg-popover p-3 text-[13px] leading-5 text-popover-foreground shadow-lg">
      <Layers className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
      <div className="min-w-0 flex-1">
        <b className="font-medium">{c.after === null ? "Compacting this chat…" : "Chat compacted"}</b>
        <p className="text-muted-foreground">
          {c.after === null
            ? `The context window is ${c.before}% full. Atlas is picking the lines to keep from older file reads and searches.`
            : `Context went from ${c.before}% to ${c.after}%. Older file reads and searches were cut to the lines that matter; Atlas can read them again.`}
        </p>
      </div>
      <button type="button" onClick={atlas.dismissCompaction} aria-label="Dismiss"
              className="rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground"><X className="h-3.5 w-3.5" /></button>
    </div>
  )
}
