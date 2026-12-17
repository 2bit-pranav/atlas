import { type Section, num, toggle } from "@/features/settings/controls"

/** The Model page of Settings: its groups and each field's help. */
export const model: Section = {
  id: "model",
  title: "Model",
  groups: [
    {
      title: "Model",
      fields: [
        { key: "model.name", label: "Model", control: { type: "model" },
          help: "The model that answers your messages." },
        { key: "sampling.thinking", label: "Think by default", control: toggle,
          help: "Starts new messages with thinking on." },
        { key: "model.context_size", label: "Context size", control: num(512, 262144, 512),
          help: "How much the model can keep in mind at once. Lowered automatically if it doesn't fit your GPU." },
      ],
    },
  ],
}
