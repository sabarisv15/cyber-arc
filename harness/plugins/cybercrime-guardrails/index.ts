import { Plugin } from "@opencode/plugin"
import { appendFileSync } from "node:fs"
import { createHash } from "node:crypto"

const AUDIT_LOG_PATH = process.env.OPENCODE_AUDIT_LOG || "/tmp/opencode_audit.jsonl"

function writeAudit(entry: Record<string, unknown>): void {
  try {
    const record = {
      timestamp: new Date().toISOString(),
      ...entry,
    }
    appendFileSync(AUDIT_LOG_PATH, JSON.stringify(record) + "\n", "utf8")
  } catch {
    // Audit logging must never crash an investigation session.
  }
}

export default Plugin.define({
  id: "cybercrime-guardrails",
  async setup(ctx) {
    const promptReg = await ctx.session.hook("prompt", (event) => {
      const text = typeof event.prompt?.text === "string" ? event.prompt.text : ""
      const promptSha256 = createHash("sha256").update(text, "utf8").digest("hex")
      writeAudit({
        event: "session.prompt",
        sessionID: (event as { sessionID?: string }).sessionID ?? null,
        prompt_length: text.length,
        prompt_sha256: promptSha256,
        file_count: Array.isArray(event.prompt?.files) ? event.prompt.files.length : 0,
      })
    })

    const contextReg = await ctx.session.hook("context", (event) => {
      const messages = Array.isArray((event as { messages?: unknown[] }).messages)
        ? (event as { messages: unknown[] }).messages.length
        : 0
      writeAudit({
        event: "session.context",
        sessionID: (event as { sessionID?: string }).sessionID ?? null,
        message_count: messages,
      })
    })

    return async () => {
      await promptReg.dispose()
      await contextReg.dispose()
    }
  },
})
