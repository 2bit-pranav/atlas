import { useState } from "react"
import { Download, Undo2 } from "lucide-react"
import { undoEdit, needsToken } from "@/api/client"
import type { ChangedFile } from "@/api/types"
import { FileLink } from "@/features/chat/FileLink"
import { Tip } from "@/components/ui/tip"
import { formatBytes } from "@/lib/format"

type Chip = { key: string; label: string; badge: string; detail: string; broken?: string; link: string; saveAs?: string; undo?: boolean }

/** One chip per file, and one per folder of several: the copies of several files come as one zip. */
function chips(files: ChangedFile[]): Chip[] {
  const out: Chip[] = []
  const folders = new Map<string, ChangedFile[]>()
  const inFolder = (f: ChangedFile) => f.name.slice(0, Math.max(0, f.name.indexOf("/")))
  for (const f of files) {
    const cut = f.name.indexOf("/")
    if (cut < 0 || files.filter((g) => inFolder(g) === inFolder(f)).length === 1) {
      const label = f.name.split("/").pop() ?? f.name
      const badge = label.includes(".") ? label.split(".").pop()!.slice(0, 4).toUpperCase() : "FILE"
      out.push({ key: f.name, label, badge, link: f.name, broken: f.broken && `Does not open as a ${badge} file`,
                 detail: `${f.change === "created" ? "Created" : "Updated"} · ${formatBytes(f.size)}`, undo: f.undo })
      continue
    }
    const folder = f.name.slice(0, cut)
    if (!folders.has(folder)) {
      folders.set(folder, [])
      out.push({ key: `${folder}/`, label: folder, badge: "ZIP", link: folder, saveAs: `${folder}.zip`, detail: "" })
    }
    folders.get(folder)!.push(f)
  }
  for (const chip of out) {
    const inside = folders.get(chip.label)
    if (chip.badge !== "ZIP" || !inside) continue
    const broken = inside.filter((f) => f.broken).length
    chip.detail = `${inside.length} file${inside.length > 1 ? "s" : ""} · ${formatBytes(inside.reduce((n, f) => n + f.size, 0))}`
    chip.broken = broken ? `${broken} of ${inside.length} files do not open` : undefined
  }
  return out
}

/** Files this answer created or changed, to download; an edited one can be put back (web UI only). */
export function ProducedFiles({ files, chatId, turnId }: { files: ChangedFile[]; chatId: string; turnId?: string }) {
  const [undone, setUndone] = useState<Record<string, string>>({})
  const undo = (name: string) => {
    if (!turnId) return
    undoEdit(chatId, name, turnId).then(() => setUndone((u) => ({ ...u, [name]: "Put back as it was" })),
                                        (e: Error) => setUndone((u) => ({ ...u, [name]: e.message })))
  }
  return (
    <div className="mt-3 flex flex-wrap gap-2">
      {chips(files).map((c) => (
        <div key={c.key} className="flex items-center gap-3 rounded-lg border bg-muted p-2 pr-1.5">
          <span className="flex h-8 w-8 items-center justify-center rounded bg-primary/10 text-[10px] font-semibold text-primary">{c.badge}</span>
          <span className="min-w-0">
            <span className="block max-w-48 truncate text-sm font-medium" title={c.label}>{c.label}</span>
            {c.broken ? (
              <span className="block text-xs text-destructive" title={c.broken}>{c.broken}</span>
            ) : (
              <span className="block text-xs text-muted-foreground">{undone[c.link] ?? c.detail}</span>
            )}
          </span>
          {c.undo && turnId && !needsToken() && !undone[c.link] && (
            <Tip label="Undo this answer's changes to the file">
              <button type="button" onClick={() => undo(c.link)} aria-label={`Undo changes to ${c.label}`}
                      className="flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground hover:bg-background hover:text-foreground">
                <Undo2 className="h-3.5 w-3.5" />
              </button>
            </Tip>
          )}
          <Tip label={c.saveAs ? "Download as a zip" : "Download"}>
            <FileLink chatId={chatId} name={c.link} download saveAs={c.saveAs}
                      className="flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground hover:bg-background hover:text-foreground">
              <Download className="h-3.5 w-3.5" />
            </FileLink>
          </Tip>
        </div>
      ))}
    </div>
  )
}
