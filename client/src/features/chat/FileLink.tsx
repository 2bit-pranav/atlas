/** Links to and images of a chat's files. */

import type { ReactNode } from "react"

import { fileUrl } from "@/api/client"

export function FileLink({ chatId, name, download = false, className, title, children }: {
  chatId: string; name: string; download?: boolean; className?: string; title?: string; children: ReactNode
}) {
  return download
    ? <a href={fileUrl(chatId, name, true)} className={className} title={title}>{children}</a>
    : <a href={fileUrl(chatId, name)} target="_blank" rel="noreferrer" className={className} title={title}>{children}</a>
}

export function FileImage({ chatId, name, className }: { chatId: string; name: string; className?: string }) {
  return <img src={fileUrl(chatId, name)} alt={name} className={className} />
}
