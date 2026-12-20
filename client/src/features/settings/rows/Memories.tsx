/** Settings > Memory: every saved memory, each deletable. */

import { useEffect, useState } from "react"
import { Brain, Trash2 } from "lucide-react"
import * as api from "@/api/client"
import type { SavedMemory } from "@/api/types"
import { Empty } from "@/components/ui/Empty"
import { timeAgo } from "@/lib/time"

export function Memories() {
  const [items, setItems] = useState<SavedMemory[] | null>(null)
  useEffect(() => { api.listMemories().then(setItems).catch(() => setItems([])) }, [])
  if (items === null) return <p className="text-sm text-muted-foreground">Loading…</p>
  if (!items.length) return <Empty icon={Brain} title="Nothing saved yet" text={`Ask Atlas to remember something, like "remember that I prefer short answers".`} />
  return (
    <ul className="divide-y rounded-lg border">
      {items.map((m) => (
        <li key={m.id} className="flex items-start gap-3 px-3 py-2 text-sm">
          <span className="min-w-0 flex-1">
            <span className="block">{m.text}</span>
            <span className="block text-xs text-muted-foreground">
              m{m.id}{m.replaces ? ` · updates m${m.replaces}` : ""} · from "{m.chat_title || "Untitled chat"}" · {timeAgo(m.created_at, Date.now())}
            </span>
          </span>
          <button type="button" aria-label={`Delete memory m${m.id}`} className="rounded p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
                  onClick={async () => { await api.deleteMemory(m.id); setItems(items.filter((x) => x.id !== m.id)) }}>
            <Trash2 className="h-3.5 w-3.5" />
          </button>
        </li>
      ))}
    </ul>
  )
}
