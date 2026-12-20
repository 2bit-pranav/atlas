import { Keyboard } from "lucide-react"
import { Kbd } from "@/components/ui/Kbd"

/** A shortcut's keys, drawn as a Settings row's control. */
export const shortcutKeys = (keys: string[]) => function ShortcutKeys() {
  return (
    <span className="flex items-center gap-1">
      <Keyboard className="mr-1 h-3.5 w-3.5 text-muted-foreground" />
      {keys.map((k) => <Kbd key={k}>{k}</Kbd>)}
    </span>
  )
}
