/** Settings > General: the rows that are controls of their own (theme). */

import { Monitor } from "lucide-react"
import { setPrefs, usePrefs } from "@/state/prefs"
import { cn } from "@/lib/cn"

export function Theme() {
  const { theme } = usePrefs()
  return (
    <div className="flex rounded-lg border p-0.5">
      {(["system", "light", "dark"] as const).map((t) => (
        <button key={t} type="button" onClick={() => setPrefs({ theme: t })}
                className={cn("flex items-center gap-1 rounded-md px-2.5 py-1 text-xs capitalize",
                              theme === t ? "bg-accent font-medium" : "text-muted-foreground")}>
          {t === "system" && <Monitor className="h-3 w-3" />}{t}
        </button>
      ))}
    </div>
  )
}
