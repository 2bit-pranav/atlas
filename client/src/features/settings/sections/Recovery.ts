import { type Section, num, slider, toggle } from "@/features/settings/controls"

/** The Recovery page of Settings: its groups and each field's help. */
export const recovery: Section = {
  id: "behaviour",
  title: "Recovery & context",
  advanced: true,
  groups: [
    {
      title: "Recovery",
      fields: [
        { key: "recovery.model_attempts", label: "Model call attempts", control: num(1, 10, 1),
          help: "How many times to try again when the model doesn't answer." },
        { key: "recovery.model_retry_delay", label: "Seconds between attempts", control: num(0, 30, 0.5) },
        { key: "recovery.tool_crash_retries", label: "Re-runs of a crashed tool", control: num(0, 5, 1) },
        { key: "recovery.tool_failure_limit", label: "Failed tool calls per turn", control: num(1, 30, 1),
          help: "After this many failed steps, Atlas stops and explains." },
        { key: "recovery.nudge_after_failure", label: "Push back when the model gives up", control: toggle,
          help: "If Atlas gives up after a failed step, asks it to try once more." },
      ],
    },
    {
      title: "Limits",
      fields: [
        { key: "limits.max_model_calls", label: "Model calls per message", control: num(1, 500, 1),
          help: "Atlas pauses after this many steps. Reply \"continue\" to go on." },
        { key: "limits.max_minutes", label: "Minutes per message", control: num(1, 240, 1) },
        { key: "limits.repeat_limit", label: "Same tool call allowed", control: num(1, 20, 1),
          help: "How often Atlas can repeat the exact same step in one message." },
      ],
    },
    {
      title: "Retries",
      fields: [
        { key: "retry.show_previous", label: "Show earlier answers", control: toggle,
          help: "On retry, Atlas sees its earlier answers and tries something different." },
        { key: "retry.previous_limit", label: "Earlier answers quoted", control: num(1, 5, 1) },
        { key: "retry.previous_chars", label: "Characters per quote", control: num(100, 4000, 50) },
        { key: "retry.instructions", label: "Retry instruction", control: { type: "textarea", rows: 3 } },
        { key: "retry.temperature_boost", label: "Temperature boost", control: slider(0, 1, 0.05),
          help: "Makes retried answers more varied." },
        { key: "retry.presence_penalty", label: "Presence penalty on retry", control: slider(-2, 2, 0.05),
          help: "Used when it is higher than the normal presence penalty." },
        { key: "retry.new_seed", label: "New seed per retry", control: toggle },
      ],
    },
    {
      title: "Context",
      fields: [
        { key: "context.conversation_manager", label: "Conversation manager",
          control: { type: "select", options: ["trim", "null"] },
          help: "Trim: cuts old file reads to the lines that matter so long chats fit. Null: keeps everything." },
        { key: "context.window", label: "Context window", control: num(512, 262144, 512) },
        { key: "context.prune_trigger_ratio", label: "Trim at", control: slider(0.1, 0.95, 0.05) },
        { key: "context.prune_target_ratio", label: "Trim down to", control: slider(0.05, 0.9, 0.05) },
      ],
    },
  ],
}
