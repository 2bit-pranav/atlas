// The live fold against the shared cases the stored fold (server/run/transcript.py) also runs.
import { readFileSync } from "node:fs"
import { describe, expect, it } from "vitest"
import type { Part, RunEvent } from "@/api/types"
import { emptyLive, fold } from "@/features/chat/transcript"

const cases: { name: string; events: RunEvent[]; parts: Part[] }[] = JSON.parse(
  readFileSync(new URL("../../../../tests/fixtures/transcript.json", import.meta.url), "utf-8"),
)

describe("fold", () => {
  it.each(cases)("$name", ({ events, parts }) => {
    const live = emptyLive()
    for (const e of events) fold(live, e)
    expect(live.parts).toEqual(parts)
  })
})
