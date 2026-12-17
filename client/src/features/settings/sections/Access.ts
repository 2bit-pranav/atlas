import { type Section, num, toggle, text } from "@/features/settings/controls"

/** The Access page of Settings: its groups and each field's help. */
export const access: Section = {
  id: "access",
  title: "Access",
  groups: [
    {
      title: "Allowed folders",
      fields: [
        { key: "access.folders", label: "Folders", control: { type: "list" },
          help: "Folders Atlas can work in, one per line. Subfolders are included." },
        { key: "access.ask_outside", label: "Ask before going outside them", control: toggle,
          help: "Asks you first when Atlas needs something outside these folders." },
        { key: "access.index_folders", label: "Search inside documents in these folders", control: toggle,
          help: "Lets Atlas find documents in these folders by what they say." },
        { key: "access.mode", label: "Mode", control: { type: "select", options: ["look", "ask", "work"] },
          help: "Look: only reads. Ask: asks before changing anything. Work: changes files without asking, but asks before deleting." },
      ],
    },
    {
      title: "Approvals",
      fields: [
        { key: "approvals.timeout", label: "Seconds to wait for an answer", control: num(30, 120, 5),
          help: "If you don't answer in time, the request is denied." },
      ],
    },
  ],
}
