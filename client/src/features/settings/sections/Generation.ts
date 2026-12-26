import { type Section, num, slider } from "@/features/settings/controls"

/** The Generation page of Settings: its groups and each field's help. */
export const generation: Section = {
  id: "generation",
  title: "Generation",
  advanced: true,
  groups: [
    {
      title: "Sampling",
      fields: [
        { key: "sampling.temperature", label: "Temperature", control: slider(0, 2, 0.05),
          help: "Higher gives more varied answers, lower more predictable ones." },
        { key: "sampling.top_p", label: "Top P", control: slider(0, 1, 0.01),
          help: "Picks only from the likeliest words, up to this share." },
        { key: "sampling.thinking_temperature", label: "Temperature when thinking", control: slider(0, 2, 0.05),
          help: "Used instead of Temperature when thinking is on." },
        { key: "sampling.thinking_top_p", label: "Top P when thinking", control: slider(0, 1, 0.01),
          help: "Used instead of Top P when thinking is on." },
        { key: "sampling.top_k", label: "Top K", control: num(0, 200, 1),
          help: "Picks only from this many of the likeliest words. 0 turns it off." },
        { key: "sampling.min_p", label: "Min P", control: slider(0, 1, 0.01),
          help: "Skips words far less likely than the top choice." },
        { key: "sampling.max_tokens", label: "Max tokens", control: num(1, 32768, 1),
          help: "The longest a single reply can be." },
      ],
    },
    {
      title: "Penalties",
      fields: [
        { key: "sampling.repeat_penalty", label: "Repeat penalty", control: slider(0.5, 2, 0.01) },
        { key: "sampling.presence_penalty", label: "Presence penalty", control: slider(-2, 2, 0.05) },
        { key: "sampling.frequency_penalty", label: "Frequency penalty", control: slider(-2, 2, 0.05) },
      ],
    },
  ],
}
