import { Keyboard } from "lucide-react"
import { SHORTCUTS } from "@/lib/shortcuts"
import { Kbd } from "@/components/ui/Kbd"
import type { Section } from "@/features/settings/controls"

export const shortcuts: Section = {
  id: "shortcuts",
  title: "Shortcuts",
  groups: [
    {
      title: "Keyboard",
      fields: SHORTCUTS.map((s) => ({
        key: `shortcut.${s.action}`,
        label: s.label,
        control: {
          type: "custom" as const,
          component: () => (
            <span className="flex items-center gap-1">
              <Keyboard className="mr-1 h-3.5 w-3.5 text-muted-foreground" />
              {s.keys.map((k) => <Kbd key={k}>{k}</Kbd>)}
            </span>
          ),
        },
      })),
    },
  ],
}
