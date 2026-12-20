import { SHORTCUTS } from "@/lib/shortcuts"
import type { Section } from "@/features/settings/controls"
import { shortcutKeys } from "@/features/settings/rows/ShortcutKeys"

/** The Shortcuts page of Settings: every keyboard shortcut, read-only. */
export const shortcuts: Section = {
  id: "shortcuts",
  title: "Shortcuts",
  groups: [
    {
      title: "Keyboard",
      fields: SHORTCUTS.map((s) => ({
        key: `shortcut.${s.action}`,
        label: s.label,
        control: { type: "custom" as const, component: shortcutKeys(s.keys) },
      })),
    },
  ],
}
