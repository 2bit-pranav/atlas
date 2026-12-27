import { describe, expect, it } from "vitest"
import type { Part } from "@/api/types"
import { approvalQuestion } from "@/features/chat/approvalQuestion"

const ask = (command: string, request: "access" | "tool" | "page" = "access"): Extract<Part, { kind: "approval" }> =>
  ({ kind: "approval", id: "1", request, command, status: "pending", expires_at: 0 })

describe("approval questions", () => {
  it("names the file for file operations, keeping the path a detail", () => {
    expect(approvalQuestion(ask("create C:\\Work\\Reports\\invoices.xlsx"))).toEqual(
      { title: "OK to save invoices.xlsx in Reports?", showCommand: false })
    expect(approvalQuestion(ask("delete (to the Recycle Bin) C:\\Users\\me\\Docs\\old.pdf")).title).toBe(
      "OK to delete old.pdf? It goes to the Recycle Bin.")
  })

  it("always shows what runs: tools, and anything after outside content", () => {
    expect(approvalQuestion(ask("github_create_issue {}", "tool"))).toEqual({ title: "OK to use github create issue?", showCommand: true })
    expect(approvalQuestion(ask('web_search {"query": "x"}', "tool"))).toEqual({ title: "OK to search the web?", showCommand: true })
    expect(approvalQuestion(ask("create C:\\Work\\x.txt", "page")).showCommand).toBe(true)
  })
})
