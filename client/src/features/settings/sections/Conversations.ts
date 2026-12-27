import type { Section } from "@/features/settings/controls"
import { Export, Import, DeleteAll } from "@/features/settings/rows/Conversations"

/** The Conversations page of Settings: import, export, delete all. */
export const conversations: Section = {
  id: "conversations",
  title: "Conversations",
  groups: [
    {
      title: "Import and export",
      fields: [
        { key: "chats.export", label: "Export all conversations", control: { type: "custom", component: Export },
          help: "Saves all your chats to one file." },
        { key: "chats.import", label: "Import conversations", control: { type: "custom", component: Import },
          help: "Adds chats from a file exported from Atlas." },
      ],
    },
    {
      title: "Danger zone",
      fields: [
        { key: "chats.delete", label: "Delete all conversations", control: { type: "custom", component: DeleteAll },
          help: "Removes every chat and its files." },
      ],
    },
  ],
}
