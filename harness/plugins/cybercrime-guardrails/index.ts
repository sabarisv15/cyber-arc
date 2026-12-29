/**
 * Cyber-Arc Guardrails & PostgreSQL Audit/Chat Persistence Plugin (OpenCode V2)
 *
 * Implements Problem Statement requirements:
 *   - FR-11.1..11.3: Per-case chat message persistence in local PostgreSQL
 *                    with strict case isolation (never leaks across cases).
 *   - FR-13.1..13.2: Append-only audit logging directly to PostgreSQL audit_log
 *                    with username, role, computer_name, timestamp, case_id,
 *                    and model_version.
 *   - Section 16 Security: Zero case data written to plaintext log files outside
 *                          the local PostgreSQL database.
 */
import { Plugin } from "@opencode/plugin"
import { execFile } from "node:child_process"
import { createHash } from "node:crypto"
import { existsSync } from "node:fs"
import { homedir } from "node:os"
import path from "node:path"

function resolveCyberDbScript(): string | null {
  const candidates = [
    process.env.CYBERARC_DB_SCRIPT,
    path.join(
      process.env.XDG_CONFIG_HOME
        ? path.join(process.env.XDG_CONFIG_HOME, "opencode")
        : path.join(homedir(), ".config", "opencode"),
      "skills",
      "cybercrime-investigation",
      "scripts",
      "cyber_db.py",
    ),
    // Desktop bundle: the app points OPENCODE_CONFIG_DIR at <bundle>/harness/config, which
    // carries the skills. Checked last so an installed ~/.config/opencode copy keeps priority.
    process.env.OPENCODE_CONFIG_DIR
      ? path.join(process.env.OPENCODE_CONFIG_DIR, "skills", "cybercrime-investigation", "scripts", "cyber_db.py")
      : undefined,
  ].filter((p): p is string => Boolean(p))

  for (const p of candidates) {
    if (existsSync(p)) return p
  }
  return null
}

function runCyberDb(args: string[]): void {
  const script = resolveCyberDbScript()
  if (!script) return
  if (!process.env.CYBERARC_DATABASE_URL && !existsSync(path.join(homedir(), ".config", "opencode", "cyberarc-pg.env"))) {
    return
  }
  try {
    execFile(
      process.env.CYBERARC_PYTHON_BIN || "python3",
      [script, ...args],
      { timeout: 10000, env: process.env },
      () => {
        // Non-blocking audit/chat persistence must never crash an active investigation.
      },
    )
  } catch {
    // Never interrupt live investigation flow on transient DB helper spawn failure.
  }
}

function activeCaseId(): string | null {
  const raw = (process.env.CYBERARC_CASE_ID || "").trim()
  return /^\d+$/.test(raw) ? raw : null
}

export default Plugin.define({
  id: "cybercrime-guardrails",
  async setup(ctx) {
    const promptReg = await ctx.session.hook("prompt", (event) => {
      const text = typeof event.prompt?.text === "string" ? event.prompt.text : ""
      const promptSha256 = createHash("sha256").update(text, "utf8").digest("hex")
      const sessionID = String((event as { sessionID?: string }).sessionID ?? "unknown")
      const caseId = activeCaseId()
      const user = process.env.CYBERARC_USER || "io_default"
      const role = process.env.CYBERARC_ROLE || "IO"
      const modelVersion = process.env.CYBERARC_MODEL_VERSION || ""
      const modelSha256 = process.env.CYBERARC_MODEL_SHA256 || ""

      // FR-13.1 + FR-15.9: Append-only audit entry in PostgreSQL with model version + SHA-256
      const auditArgs = [
        "audit-append",
        "--action",
        "session_prompt",
        "--user",
        user,
        "--role",
        role,
        "--model-version",
        modelVersion,
        "--model-sha256",
        modelSha256,
        "--details-json",
        JSON.stringify({
          session_id: sessionID,
          prompt_length: text.length,
          prompt_sha256: promptSha256,
          file_count: Array.isArray(event.prompt?.files) ? event.prompt.files.length : 0,
        }),
      ]
      if (caseId) auditArgs.push("--case-id", caseId)
      runCyberDb(auditArgs)

      // FR-11.1..11.3 + FR-15.9: Persist user message scoped strictly to active case_id
      if (caseId && text.length > 0) {
        runCyberDb([
          "chat-save",
          "--case-id",
          caseId,
          "--session-id",
          sessionID,
          "--role",
          "user",
          "--content",
          text,
          "--user",
          user,
          "--model-version",
          modelVersion,
          "--model-sha256",
          modelSha256,
        ])
      }
    })

    const contextReg = await ctx.session.hook("context", (event) => {
      const sessionID = String((event as { sessionID?: string }).sessionID ?? "unknown")
      const messages = Array.isArray((event as { messages?: unknown[] }).messages)
        ? (event as { messages: unknown[] }).messages.length
        : 0
      const caseId = activeCaseId()
      const user = process.env.CYBERARC_USER || "io_default"
      const role = process.env.CYBERARC_ROLE || "IO"
      const modelVersion = process.env.CYBERARC_MODEL_VERSION || ""
      const modelSha256 = process.env.CYBERARC_MODEL_SHA256 || ""

      const auditArgs = [
        "audit-append",
        "--action",
        "session_context",
        "--user",
        user,
        "--role",
        role,
        "--model-version",
        modelVersion,
        "--model-sha256",
        modelSha256,
        "--details-json",
        JSON.stringify({
          session_id: sessionID,
          message_count: messages,
        }),
      ]
      if (caseId) auditArgs.push("--case-id", caseId)
      runCyberDb(auditArgs)
    })

    return async () => {
      await promptReg.dispose()
      await contextReg.dispose()
    }
  },
})
