import type { Part } from "@/api/types"
import type { ToolPart } from "@/features/chat/ToolCalls"
import { savedMemory } from "@/features/chat/MemoryNote"

/** Parts as they are drawn: a stretch of work between two texts is one
 * reasoning block followed by its tool calls and approvals. The tools sit in
 * the work panel, and "Reasoning" repeated per model call read as noise. A saved
 * memory is its own item, so the user always sees it. */
type Item =
  | { tools: ToolPart[]; index: number }
  | { memory: ToolPart; index: number }
  | { reasoning: string; index: number; last: number }
  | { part: Exclude<Part, ToolPart | { kind: "reasoning" }>; index: number }

export function groupParts(parts: Part[]): Item[] {
  const out: Item[] = []
  let work: Item[] = []
  const flush = () => { out.push(...work); work = [] }
  parts.forEach((part, index) => {
    const memory = savedMemory(part)
    if (memory) {
      flush()
      out.push({ memory, index })
    } else if (part.kind === "reasoning") {
      const r = work.find((w) => "reasoning" in w)
      if (r && "reasoning" in r) { r.reasoning += "\n\n" + part.text; r.last = index }
      else work.unshift({ reasoning: part.text, index, last: index })
    } else if (part.kind === "tool") {
      const t = work.find((w) => "tools" in w)
      if (t && "tools" in t) t.tools.push(part)
      else work.push({ tools: [part], index })
    } else if (part.kind === "approval") {
      work.push({ part, index })
    } else {
      flush()
      out.push({ part, index })
    }
  })
  flush()
  return out
}
