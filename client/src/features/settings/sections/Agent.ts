import { type Section, toggle, text } from "@/features/settings/controls"

/** The Agent page of Settings: its groups and each field's help. */
export const agent: Section = {
  id: "agent",
  title: "Agent",
  groups: [
    {
      title: "Instructions",
      fields: [
        { key: "system_prompt", label: "System prompt", control: { type: "textarea", rows: 8 },
          help: "Extra instructions Atlas follows in every chat." },
      ],
    },
    {
      title: "Built-in tools",
      fields: [
        { key: "tools.builtin.shell", label: "shell", control: toggle,
          help: "Lets Atlas run commands on your computer. Asks you before each one." },
        { key: "tools.atlas.read_file", label: "read_file", control: toggle,
          help: "Reads your files: PDF, Word, Excel, CSV, text and images." },
        { key: "tools.atlas.create_file", label: "create_file", control: toggle,
          help: "Creates Word, PDF, Excel and text files." },
        { key: "tools.atlas.edit_file", label: "edit_file", control: toggle,
          help: "Edits your files in place. Every edit can be undone." },
        { key: "tools.atlas.run_skill", label: "run_skill", control: toggle,
          help: "Merges, splits and converts files using your skills." },
        { key: "tools.atlas.calculate", label: "calculate", control: toggle,
          help: "Does exact math: totals, averages and percentages." },
        { key: "tools.atlas.dates", label: "dates", control: toggle,
          help: "Counts days, weekdays and working days between dates." },
        { key: "tools.atlas.find_files", label: "find_files", control: toggle,
          help: "Finds files by their name or by what's inside them." },
        { key: "tools.atlas.list_folder", label: "list_folder", control: toggle, help: "Shows what's in a folder." },
        { key: "tools.atlas.copy_file", label: "copy_file", control: toggle, help: "Copies files and folders." },
        { key: "tools.atlas.move_file", label: "move_file", control: toggle,
          help: "Moves and renames files." },
        { key: "tools.atlas.web_search", label: "web_search", control: toggle,
          help: "Searches the web and cites its sources. Needs an Exa key." },
        { key: "tools.atlas.read_url", label: "read_url", control: toggle,
          help: "Reads a web page from its link. Needs an Exa key." },
        { key: "web.exa_key", label: "Exa key", control: { type: "exaKey" },
          help: "Turns on web search and reading links. Get one at exa.ai." },
        { key: "tools.atlas.delete_file", label: "delete_file", control: toggle,
          help: "Moves files to the Recycle Bin." },
        { key: "tools.ask", label: "Always ask before", control: { type: "list" },
          help: "Tools that need your OK every time, one per line." },
      ],
    },
  ],
}
