import { Brain } from "lucide-react"
import type { Part } from "@/api/types"

type ToolPart = Extract<Part, { kind: "tool" }>

/** A `remember` call that saved: shown as a note in the answer, never folded into the tool calls. */
export const savedMemory = (part: Part): ToolPart | null =>
  part.kind === "tool" && part.name === "remember" && part.status === "success" ? part : null

const fact = (part: ToolPart) => {
  const args = part.args as { fact?: unknown } | null
  return typeof args?.fact === "string" ? args.fact : ""
}

/** "Memory saved" or "Memory updated", with what was saved. */
export function MemoryNote({ part }: { part: ToolPart }) {
  const updated = part.text.startsWith("Memory updated")
  return (
    <p role="status" className="my-2 flex items-start gap-2 rounded-lg border border-border bg-muted/40 px-3 py-2 text-[13px] leading-5">
      <Brain className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
      <span><b className="font-medium">{updated ? "Memory updated" : "Memory saved"}</b>{fact(part) && <span className="text-muted-foreground"> · {fact(part)}</span>}</span>
    </p>
  )
}
