import { type Section, toggle } from "@/features/settings/controls"
import { Memories } from "@/features/settings/rows/Memories"

/** The Memory page of Settings: whether Atlas may remember, and what it has saved. */
export const memory: Section = {
  id: "memory",
  title: "Memory",
  groups: [
    {
      title: "Memory",
      fields: [
        { key: "tools.atlas.remember", label: "Remember when asked", control: toggle,
          help: "Atlas saves what you ask it to remember and uses it in later chats. A memory from a version you replaced by retrying or editing stays with that version." },
        { key: "memories", label: "Saved memories", control: { type: "custom", component: Memories, wide: true },
          help: "Chats that read web pages or other outside content never save to memory." },
      ],
    },
  ],
}
