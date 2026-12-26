import { ShieldAlert } from "lucide-react"
import { cn } from "@/lib/cn"

/** Something wrong with the answer: a limit ended it (red), a source spoke to the assistant, or figures had no source. */
export function GuardNote({ text, level }: { text: string; level?: string }) {
  const error = level === "error"
  return (
    <p role="note" className={cn("my-2 flex gap-2 rounded-lg border px-3 py-2 text-[13px] leading-5 text-foreground",
                                 error ? "border-destructive/40 bg-destructive/5" : "border-amber-500/40 bg-amber-500/5")}>
      <ShieldAlert className={cn("mt-0.5 h-4 w-4 shrink-0", error ? "text-destructive" : "text-amber-600")} aria-hidden />
      <span>{text}</span>
    </p>
  )
}
