import { describe, expect, it } from "vitest"
import type { Part } from "@/api/types"
import { groupParts } from "@/features/chat/groupParts"

const tool = (id: string): Part => ({ kind: "tool", id, name: "read_text", args: {}, status: "success", text: "" })
const parts: Part[] = [
  { kind: "reasoning", text: "a" }, tool("1"), { kind: "reasoning", text: "b" }, tool("2"),
  { kind: "reasoning", text: "c" }, { kind: "text", text: "Done." },
]

describe("items", () => {
  it("keeps each reasoning in place in the chat layout", () => {
    expect(groupParts(parts).map((i) => ("reasoning" in i ? "R" : "tools" in i ? `T${i.tools.length}` : "part" in i ? i.part.kind : "M")))
      .toEqual(["reasoning", "T1", "reasoning", "T1", "reasoning", "text"])
  })

  it("keeps a saved memory as its own item, never inside a tool group", () => {
    const saved: Part = { kind: "tool", id: "m", name: "remember", args: { fact: "x" }, status: "success", text: "Memory saved (m1): x" }
    const shape = (merge: boolean) => groupParts([tool("1"), saved, tool("2")], merge)
      .map((i) => ("memory" in i ? "M" : "tools" in i ? `T${i.tools.length}` : "other"))
    expect(shape(false)).toEqual(["T1", "M", "T1"])
    expect(shape(true)).toEqual(["T1", "M", "T1"])
  })

  it("merges a stretch of work into one reasoning and one tool group in the app view", () => {
    const out = groupParts(parts, true)
    expect(out.map((i) => ("reasoning" in i ? "R" : "tools" in i ? `T${i.tools.length}` : "part" in i ? i.part.kind : "M"))).toEqual(["R", "T2", "text"])
    expect(out[0]).toMatchObject({ reasoning: "a\n\nb\n\nc", index: 0, last: 4 })
  })
})
