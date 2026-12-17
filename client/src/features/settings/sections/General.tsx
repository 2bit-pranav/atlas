import { useEffect, useState } from "react"
import { Monitor } from "lucide-react"
import * as api from "@/api/client"
import { Button } from "@/components/ui/Button"
import { setPrefs, usePrefs } from "@/state/prefs"
import { cn } from "@/lib/cn"
import { type Section, pref } from "@/features/settings/controls"

function Theme() {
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
function Details() {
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

export const general: Section = {
  id: "general",
  title: "General",
  groups: [
    {
      title: "Appearance",
      fields: [
        { key: "pref.theme", label: "Theme", control: { type: "custom", component: Theme } },
        { key: "pref.showStats", label: "Show generation stats", control: pref("showStats"),
          help: "Shows speed and time under each answer." },
        { key: "pref.showContextMeter", label: "Show context meter", control: pref("showContextMeter"),
          help: "Shows how full the chat is, under the message box." },
        { key: "pref.expandReasoning", label: "Expand reasoning", control: pref("expandReasoning"),
          help: "Opens the model's thinking by default." },
        { key: "pref.expandTools", label: "Expand tool calls", control: pref("expandTools"),
          help: "Opens each step's details by default." },
      ],
    },
    {
      title: "Scrolling",
      fields: [
        { key: "pref.autoScroll", label: "Auto-scroll while generating", control: pref("autoScroll"),
          help: "Follows the answer as it's written." },
      ],
    },
    {
      title: "Input",
      fields: [
        { key: "pref.sendOnEnter", label: "Enter sends", control: pref("sendOnEnter"),
          help: "When off, Enter adds a new line and Ctrl+Enter sends." },
      ],
    },
    {
      title: "Your details",
      fields: [
        { key: "profile", label: "Personal details", control: { type: "custom", component: Details, wide: true },
          help: "Used to fill forms in your browser. One per line. They stay on this computer." },
      ],
    },
    {
      title: "Advanced",
      fields: [
        { key: "pref.devMode", label: "Show advanced settings", control: pref("devMode"),
          help: "Shows settings for tuning the model and the server." },
      ],
    },
  ],
}
