import { PairingToken } from "@/features/settings/sections/Extension"
import { type Section, num, toggle, text } from "@/features/settings/controls"

/** The Server page of Settings: its groups and each field's help. */
export const server: Section = {
  id: "server",
  title: "Server & storage",
  advanced: true,
  groups: [
    {
      title: "llama-server",
      fields: [
        { key: "model.dir", label: "Models folder", control: text,
          help: "Where your models are kept, one folder per model." },
        { key: "model.supports_thinking", label: "Allow thinking", control: toggle,
          help: "Turn off to hide the thinking switch." },
        { key: "model.supports_vision", label: "Allow images", control: toggle,
          help: "Turn off to stop sending images to the model." },
        { key: "model.gpu_layers", label: "GPU layers", control: text, help: "How much of the model runs on the GPU: a number of layers, or 'all'." },
        { key: "model.threads", label: "CPU threads", control: num(1, 128, 1) },
        { key: "model.batch_size", label: "Batch size", control: num(1, 16384, 1) },
        { key: "model.ubatch_size", label: "Micro-batch size", control: num(1, 16384, 1) },
        { key: "model.flash_attention", label: "Flash attention", control: toggle },
        { key: "model.jinja", label: "Jinja templates", control: toggle },
        { key: "model.reasoning", label: "Reasoning format", control: { type: "select", options: ["auto", "on", "off"] } },
        { key: "model.parallel_slots", label: "Parallel slots", control: num(1, 8, 1) },
        { key: "llamacpp.binary", label: "Binary", control: text },
        { key: "llamacpp.subcommand", label: "Subcommand", control: text },
        { key: "llamacpp.extra_args", label: "Extra arguments", control: { type: "list" }, help: "Extra llama-server options, one per line." },
      ],
    },
    {
      title: "Browser extension",
      fields: [
        { key: "extension.token", label: "Pairing token", control: { type: "custom", component: PairingToken, wide: true },
          help: "Lets the extension use Atlas. Reset it to disconnect the extension." },
      ],
    },
    {
      title: "Ports",
      fields: [
        { key: "ports.llama", label: "llama-server", control: num(1, 65535, 1) },
        { key: "ports.backend", label: "Backend", control: num(1, 65535, 1) },
        { key: "ports.client", label: "Web UI", control: num(1, 65535, 1),
          help: "Takes effect after you stop and start Atlas." },
      ],
    },
    {
      title: "Storage",
      fields: [
        { key: "paths.data_dir", label: "Data folder", control: text },
        { key: "snapshots.dir", label: "Snapshots folder", control: text, help: "Inside the data folder." },
        { key: "skills.dir", label: "Skills folder", control: text },
        { key: "mcp.config", label: "MCP config file", control: text },
        { key: "mcp.startup_timeout", label: "MCP startup timeout (s)", control: num(1, 600, 1) },
      ],
    },
  ],
}
