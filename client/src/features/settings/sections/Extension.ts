import type { Section } from "@/features/settings/controls"
import { Status } from "@/features/settings/rows/Extension"

/** The Extension page of Settings: whether the browser extension is connected. */
export const extension: Section = {
  id: "extension",
  title: "Extension",
  groups: [
    {
      title: "Browser extension",
      fields: [
        { key: "extension.status", label: "Atlas in Edge or Chrome", control: { type: "custom", component: Status, wide: true },
          help: "Ask about any page, explain selected text, save tables and fill forms from a side panel." },
      ],
    },
  ],
}
