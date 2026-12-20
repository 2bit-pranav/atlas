/** Settings > General: the rows that are controls of their own (theme, personal details). */

import { useEffect, useState } from "react"
import { Monitor } from "lucide-react"
import * as api from "@/api/client"
import { Button } from "@/components/ui/Button"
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

/** The details the extension's form fill uses. They stay on this computer. */
export function Details() {
  const [text, setText] = useState<string | null>(null)
  const [saved, setSaved] = useState("")
  useEffect(() => {
    api.getProfile().then((r) => {
      setText(r.text)
      setSaved(r.text)
    }).catch(() => setText(""))
  }, [])
  return (
    <div className="space-y-2">
      <textarea rows={6} value={text ?? ""} onChange={(e) => setText(e.target.value)}
                placeholder={"Name: Your Name\nRoll no: 21CS045\nEmail: you@example.com\nPhone: +91 98765 43210\nAddress: 12 Lake Road, Pune 411001"}
                className="w-full rounded-md border bg-background p-2.5 font-mono text-xs leading-relaxed outline-none focus:ring-2 focus:ring-ring/30" />
      <div className="flex justify-end">
        <Button size="sm" disabled={text === null || text === saved} onClick={async () => setSaved((await api.putProfile(text ?? "")).text)}>
          {text !== null && text !== saved ? "Save details" : "Saved"}
        </Button>
      </div>
    </div>
  )
}
