/** Every Settings page, in nav order: one file per page in sections/. Advanced pages are listed last. */

import { general } from "@/features/settings/sections/General"
import { conversations } from "@/features/settings/sections/Conversations"
import { extension } from "@/features/settings/sections/Extension"
import { shortcuts } from "@/features/settings/sections/Shortcuts"
import { agent } from "@/features/settings/sections/Agent"
import { memory } from "@/features/settings/sections/Memory"
import { access } from "@/features/settings/sections/Access"
import { model } from "@/features/settings/sections/Model"
import { recovery } from "@/features/settings/sections/Recovery"
import { generation } from "@/features/settings/sections/Generation"
import { server } from "@/features/settings/sections/Server"
import type { Section } from "@/features/settings/controls"

export type { Control, Field, Section } from "@/features/settings/controls"

export const SECTIONS: Section[] = [general, agent, memory, access, model, extension, conversations, shortcuts, recovery, generation, server]

/** Keys shown elsewhere (Skills, MCP pages) or deliberately not editable. */
export const HIDDEN = new Set(["skills.disabled"])

export function describedKeys(): Set<string> {
  return new Set(SECTIONS.flatMap((s) => s.groups.flatMap((g) => g.fields.map((f) => f.key))))
}
