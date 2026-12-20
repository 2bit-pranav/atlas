import { type Section, pref } from "@/features/settings/controls"
import { Theme, Details } from "@/features/settings/rows/General"

/** The General page of Settings: appearance, input and your details. */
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
