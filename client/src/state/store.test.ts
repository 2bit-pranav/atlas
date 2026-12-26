import { describe, expect, it } from "vitest"

import { atlas } from "@/state/store"

describe("outside content in the chat", () => {
  it("is shown from the moment the run reports it", async () => {
    const { emptyLive } = await import("@/state/transcript")
    const internals = atlas as unknown as { pending: unknown[]; generation: number; flush: (g: number) => void }
    atlas.set({ chat: { id: "chat-1", title: "", created_at: 0, updated_at: 0, turns: [], active_run: null }, live: emptyLive() })
    internals.pending = [{ seq: 1, type: "tainted" }]
    internals.flush(internals.generation)
    expect(atlas.state.chat?.tainted).toBeTruthy()
  })
})

describe("the compaction toast", () => {
  it("follows a compaction, and stays closed once dismissed even when the events are replayed", async () => {
    const { emptyLive } = await import("@/state/transcript")
    const internals = atlas as unknown as { pending: unknown[]; generation: number; flush: (g: number) => void }
    const send = (...events: unknown[]) => { internals.pending = events; internals.flush(internals.generation) }
    const start = { seq: 4, type: "trim", state: "start", before: 78 }
    const done = { seq: 5, type: "trim", state: "done", before: 78, after: 49, shortened: 3 }
    atlas.set({ run: { id: "r1", chat_id: "chat-1", turn_id: "t1" } as never, live: emptyLive() })
    send(start)
    expect(atlas.state.compaction).toMatchObject({ chatId: "chat-1", before: 78, after: null })
    send(done)
    expect(atlas.state.compaction?.after).toBe(49)
    expect(atlas.state.live?.parts).toEqual([])          // never a part of the answer
    atlas.dismissCompaction()
    send(start, done)
    expect(atlas.state.compaction).toBeNull()
    atlas.set({ run: null, live: null })
  })
})
