/**
 * Settings > Extension: whether the browser extension is installed and connected, and Connect.
 *
 * The page and the extension talk with `postMessage`: the extension's content script runs on
 * this page and answers `atlas:hello` with whether it is connected to this Atlas. Connect hands
 * it the pairing token, which the extension checks against the backend before keeping. The
 * extension's own Connect button opens `/extension?connect=1`, which lands here.
 */

import { useCallback, useEffect, useState } from "react"
import { useSearchParams } from "react-router-dom"
import { CheckCircle2, Circle, Loader2 } from "lucide-react"

import * as api from "@/api/client"
import { usePrefs } from "@/state/prefs"
import { Button } from "@/components/ui/Button"
import { cn } from "@/lib/cn"
import type { Section } from "@/features/settings/controls"

type State = "checking" | "missing" | "unpaired" | "connected"
type Answer = { connected?: boolean; error?: string; version?: string }

/** The last look, kept while Atlas is open: a later visit shows it, and Check again looks anew. */
let last: { state: State; version: string } | null = null

/** One question to the extension; null when nothing answers (not installed, or the page loaded before it). */
function ask(message: Record<string, unknown>, wait = 1500): Promise<Answer | null> {
  return new Promise((resolve) => {
    const done = (answer: Answer | null) => {
      removeEventListener("message", listen)
      clearTimeout(timer)
      resolve(answer)
    }
    const listen = (event: MessageEvent) => {
      if (event.source === window && event.data?.type === "atlas:here") done(event.data as Answer)
    }
    addEventListener("message", listen)
    const timer = setTimeout(() => done(null), wait)
    postMessage(message, location.origin)
  })
}

const TEXT: Record<State, [string, string]> = {
  checking: ["Looking for the extension…", ""],
  missing: ["Not installed in this browser", ""],
  unpaired: ["Installed, not connected", "Connect it to use it with Atlas."],
  connected: ["Connected", "Click the Atlas icon in your browser's toolbar to open it."],
}
const code = "rounded bg-muted px-1 py-px font-mono text-xs"
const b = "font-medium text-foreground"

function Status() {
  const { devMode } = usePrefs()
  const [params, setParams] = useSearchParams()
  const [state, setStateNow] = useState<State>(last?.state ?? "checking")
  const [version, setVersion] = useState(last?.version ?? "")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const setState = useCallback((s: State, v?: string) => {
    setStateNow(s)
    if (v !== undefined) setVersion(v)
    if (s !== "checking") last = { state: s, version: v ?? last?.version ?? "" }
  }, [])

  const check = useCallback(async () => {
    const { base } = await api.getPairing()
    // The content script may still be loading: ask a few times before giving up.
    for (let i = 0; i < 3; i++) {
      const answer = await ask({ type: "atlas:hello", base }, 800)
      if (answer) {
        setState(answer.connected ? "connected" : "unpaired", answer.version ?? "")
        return answer.connected ? "connected" : "unpaired"
      }
    }
    setState("missing")
    return "missing"
  }, [setState])

  const connect = useCallback(async () => {
    setBusy(true)
    setError(null)
    try {
      const { token, base } = await api.getPairing()
      const answer = await ask({ type: "atlas:pair", token, base }, 5000)
      if (!answer) setState("missing")
      else if (answer.connected) setState("connected")
      else setError(answer.error ?? "The extension could not connect.")
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }, [setState])

  const recheck = useCallback(() => {
    setState("checking")
    setError(null)
    return check().catch((e) => {
      setState("missing")
      setError(e instanceof Error ? e.message : String(e))
      return "missing" as const
    })
  }, [check, setState])

  // Looked at once per open Atlas; `?connect=1` always looks, then connects.
  useEffect(() => {
    const connecting = Boolean(params.get("connect"))
    if (last && !connecting) return
    void recheck().then((found) => { if (connecting && found === "unpaired") void connect() })
    if (connecting) setParams({}, { replace: true })
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  // Look again when the extension's script arrives after the first look (a slow load, a reloaded extension).
  useEffect(() => {
    const ready = (event: MessageEvent) => {
      if (event.source === window && event.data?.type === "atlas:ready") void check().catch(() => undefined)
    }
    addEventListener("message", ready)
    return () => removeEventListener("message", ready)
  }, [check])

  const [title, hint] = TEXT[state]
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3">
        <span className={cn("flex h-8 w-8 shrink-0 items-center justify-center rounded-full",
                            state === "connected" ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400" : "bg-muted text-muted-foreground")}>
          {state === "checking" ? <Loader2 className="h-4 w-4 animate-spin" />
            : state === "connected" ? <CheckCircle2 className="h-4 w-4" /> : <Circle className="h-4 w-4" />}
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-sm">{title}{version && state !== "missing" && <span className="ml-2 text-xs text-muted-foreground">v{version}</span>}</p>
          {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
        </div>
        {state === "unpaired" && <Button onClick={() => void connect()} disabled={busy}>{busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}Connect</Button>}
        {state !== "checking" && <Button variant="outline" onClick={() => void recheck()}>Check again</Button>}
      </div>
      {error && <p className="text-xs text-destructive">{error}</p>}
      {state === "missing" && (
        <ol className="list-decimal space-y-1.5 pl-5 text-xs text-muted-foreground">
          {devMode && <li>Build it: <code className={code}>cd extension</code>, <code className={code}>npm install</code>, <code className={code}>npm run build</code>.</li>}
          <li>Open <code className={code}>edge://extensions</code> (or <code className={code}>chrome://extensions</code>) and turn on <b className={b}>Developer mode</b>.</li>
          <li>Click <b className={b}>Load unpacked</b> and choose the <code className={code}>extension/.output/chrome-mv3</code> folder inside Atlas.</li>
          <li>Click <b className={b}>Check again</b>, then <b className={b}>Connect</b>.</li>
        </ol>
      )}
    </div>
  )
}

/** The raw pairing token (advanced settings): for pasting by hand, or a new one to disconnect the extension. */
export function PairingToken() {
  const [token, setToken] = useState("")
  const [shown, setShown] = useState(false)
  const [copied, setCopied] = useState(false)
  const [confirm, setConfirm] = useState(false)
  useEffect(() => {
    api.getPairing().then((r) => setToken(r.token)).catch(() => setToken(""))
  }, [])
  const copy = async () => {
    await navigator.clipboard.writeText(token)
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }
  return (
    <div className="flex flex-wrap items-center gap-2">
      <code className="min-w-0 flex-1 truncate rounded-md border bg-muted/50 px-2 py-1.5 font-mono text-xs">
        {token ? (shown ? token : "•".repeat(24)) : "unavailable"}
      </code>
      <Button size="sm" variant="outline" onClick={() => setShown(!shown)}>{shown ? "Hide" : "Show"}</Button>
      <Button size="sm" variant="outline" onClick={() => void copy()} disabled={!token}>{copied ? "Copied" : "Copy"}</Button>
      {confirm ? (
        <>
          <Button size="sm" variant="ghost" onClick={() => setConfirm(false)}>Cancel</Button>
          <Button size="sm" onClick={async () => {
            setToken((await api.resetPairing()).token)
            setConfirm(false)
            last = null
          }}>Make a new token</Button>
        </>
      ) : (
        <Button size="sm" variant="outline" onClick={() => setConfirm(true)}>Reset…</Button>
      )}
    </div>
  )
}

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
