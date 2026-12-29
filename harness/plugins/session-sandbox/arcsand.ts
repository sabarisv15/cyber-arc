/**
 * ArcSand HTTP backend for the per-session sandbox plugin.
 *
 * On hosts without Bubblewrap (native Windows and macOS) the `shell` tool would otherwise run
 * model-issued commands directly on the user's machine. When ArcSand is configured, this module
 * runs them inside the session's ArcSand sandbox (a Docker container, or a Bubblewrap namespace
 * when the ArcSand server itself runs on Linux) through the ArcSand HTTP API.
 *
 * The file has two roles:
 *
 *   1. Library used by `index.ts` (settings, command preparation, path mapping, sandbox removal).
 *   2. Command-line client. The plugin rewrites every shell command into
 *        "<opencode executable>" "<this file>" "<request.json>"
 *      (run with BUN_BE_BUN=1 so the bundled OpenCode binary acts as the JavaScript runtime).
 *      No model-controlled text is ever placed on the host command line: the command lives in the
 *      request file and is only ever executed inside the sandbox.
 *
 * Sandbox layout (guest paths):
 *   /workspace/work                       <-> <session>/work   (two-way file sync)
 *   /tmp                                  <-> <session>/tmp    (two-way file sync)
 *   /workspace/input                      <-  active project directory (one-way, host is never modified)
 *   /home/user/.config/opencode/skills    <-  bundled skills (one-way)
 *
 * ArcSand denies host mounts by default, so files are copied through the ArcSand file API as tar
 * batches instead of being bind-mounted. Limits are configurable (see `syncLimits`).
 *
 * Environment:
 *   ARCSAND_URL                    ArcSand API base URL. Setting it makes ArcSand mandatory (fail closed).
 *   ARCSAND_API_TOKEN              Management token. Otherwise read from ARCSAND_ENV_FILE or the
 *                                  installed sandbox `.env`.
 *   ARCSAND_ENV_FILE               Explicit path of the ArcSand `.env` file.
 *   ARCSAND_TEMPLATE               Sandbox template (default depends on the product).
 *   ARCSAND_REQUIRED=1             Block shell commands when ArcSand is not reachable (auto-detect mode).
 *   ARCSAND_ALLOW_HOST_FALLBACK=1  Permit unsandboxed host execution when ARCSAND_URL is set but unreachable.
 *   ARCSAND_COMMAND_TIMEOUT_SECS   Hard limit for one command inside the sandbox (default 3600).
 *   ARCSAND_SYNC_MAX_FILE_MB / ARCSAND_SYNC_MAX_TOTAL_MB / ARCSAND_SYNC_MAX_FILES
 *                                  File copy limits (defaults 256 / 2048 / 20000).
 */
import { randomUUID } from "node:crypto"
import {
  closeSync,
  existsSync,
  lstatSync,
  mkdirSync,
  openSync,
  readFileSync,
  readSync,
  readdirSync,
  renameSync,
  rmSync,
  statSync,
  utimesSync,
  writeFileSync,
  writeSync,
} from "node:fs"
import { homedir } from "node:os"
import path from "node:path"

export const ARCSAND_DEFAULT_URL = "http://127.0.0.1:8085"
export const GUEST_WORK = "/workspace/work"
export const GUEST_INPUT = "/workspace/input"
export const GUEST_TMP = "/tmp"
export const GUEST_SKILLS = "/home/user/.config/opencode/skills"
const GUEST_SYNC_DIR = "/home/user/.arcsand-sync"
const PART_BYTES = 8 * 1024 * 1024
const EXIT_ARCSAND_FAILURE = 125
const SKIP_DIR_NAMES = new Set([".git", "node_modules", "__pycache__", ".venv", ".cache", ".arcsand-sync"])
const PRODUCT_DIR_NAMES = ["ArcNave", "Cyber-Arc"]

type Env = Record<string, string | undefined>

export interface ArcSandSettings {
  /** API base URL without a trailing slash. */
  readonly url: string
  /** True when ARCSAND_URL was set by the user or the desktop app (ArcSand is then mandatory). */
  readonly explicit: boolean
  readonly template: string
  readonly required: boolean
  readonly allowHostFallback: boolean
}

export interface SyncRoot {
  readonly host: string
  readonly guest: string
  /** "push": host -> sandbox only. "both": changes made in the sandbox are copied back. */
  readonly mode: "push" | "both"
}

export interface ArcSandRequest {
  readonly version: 1
  readonly url: string
  readonly template: string
  readonly sessionId: string
  /** Directory holding the sandbox id, sync manifests and the lock for this session. */
  readonly stateDir: string
  readonly command: string
  readonly cwd: string
  readonly env: Record<string, string>
  readonly timeoutSecs: number
  readonly roots: readonly SyncRoot[]
}

export interface PathMapping {
  readonly host: string
  readonly guest: string
}

// ── Settings and credentials ────────────────────────────────────────────────

function truthy(value: string | undefined): boolean {
  return /^(1|true|yes|on)$/i.test((value || "").trim())
}

function positiveInt(value: string | undefined, fallback: number): number {
  const parsed = Number.parseInt((value || "").trim(), 10)
  return Number.isFinite(parsed) && parsed > 0 ? parsed : fallback
}

export function arcsandSettings(defaultTemplate: string, env: Env = process.env): ArcSandSettings {
  const configured = (env.ARCSAND_URL || "").trim().replace(/\/+$/, "")
  return {
    url: configured || ARCSAND_DEFAULT_URL,
    explicit: configured.length > 0,
    template: (env.ARCSAND_TEMPLATE || "").trim() || defaultTemplate,
    required: truthy(env.ARCSAND_REQUIRED),
    allowHostFallback: truthy(env.ARCSAND_ALLOW_HOST_FALLBACK),
  }
}

export function syncLimits(env: Env = process.env) {
  return {
    maxFileBytes: positiveInt(env.ARCSAND_SYNC_MAX_FILE_MB, 256) * 1024 * 1024,
    maxTotalBytes: positiveInt(env.ARCSAND_SYNC_MAX_TOTAL_MB, 2048) * 1024 * 1024,
    maxFiles: positiveInt(env.ARCSAND_SYNC_MAX_FILES, 20000),
  }
}

export function parseEnvFile(text: string): Record<string, string> {
  const out: Record<string, string> = {}
  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim()
    if (!line || line.startsWith("#")) continue
    const eq = line.indexOf("=")
    if (eq <= 0) continue
    const key = line.slice(0, eq).trim()
    let value = line.slice(eq + 1).trim()
    if (value.length >= 2 && (value[0] === '"' || value[0] === "'") && value[value.length - 1] === value[0]) {
      value = value.slice(1, -1)
    }
    out[key] = value
  }
  return out
}

/** Places where the ArcSand installers keep the `.env` that holds the management token. */
export function envFileCandidates(env: Env = process.env): string[] {
  const out: string[] = []
  if (env.ARCSAND_ENV_FILE) out.push(env.ARCSAND_ENV_FILE)
  const home = homedir()
  if (process.platform === "darwin") {
    for (const product of PRODUCT_DIR_NAMES) {
      out.push(path.join(home, "Library", "Application Support", product, "sandbox", ".env"))
    }
  }
  if (env.ARCNAVE_HARNESS_DIR) out.push(path.join(env.ARCNAVE_HARNESS_DIR, "..", "sandbox", ".env"))
  if (process.platform === "win32" && env.LOCALAPPDATA) {
    for (const product of PRODUCT_DIR_NAMES) {
      out.push(path.join(env.LOCALAPPDATA, "Programs", product, "sandbox", ".env"))
    }
  }
  return out.map((candidate) => path.resolve(candidate))
}

const PLACEHOLDER_TOKENS = new Set(["", "change-me-in-production"])

export function resolveToken(env: Env = process.env): string | undefined {
  const direct = (env.ARCSAND_API_TOKEN || "").trim()
  if (!PLACEHOLDER_TOKENS.has(direct)) return direct
  for (const file of envFileCandidates(env)) {
    try {
      const token = (parseEnvFile(readFileSync(file, "utf8")).ARCSAND_API_TOKEN || "").trim()
      if (!PLACEHOLDER_TOKENS.has(token)) return token
    } catch {
      // Missing or unreadable candidate: try the next one.
    }
  }
  return undefined
}

export async function arcsandHealthy(url: string, timeoutMs = 1500): Promise<boolean> {
  try {
    const res = await fetch(`${url}/healthz`, { signal: AbortSignal.timeout(timeoutMs) })
    return res.ok
  } catch {
    return false
  }
}

// ── Path mapping between host and sandbox ───────────────────────────────────

const isWindows = process.platform === "win32"

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
}

/**
 * Rewrite host paths that appear in a command into their sandbox equivalents, so a command that
 * mentions a file the model saw through the file tools still finds it inside the sandbox.
 */
export function translateCommandPaths(command: string, mappings: readonly PathMapping[]): string {
  let out = command
  const ordered = [...mappings]
    .filter((m) => m.host && m.host !== m.guest)
    .sort((a, b) => b.host.length - a.host.length)
  for (const mapping of ordered) {
    const variants = new Set([mapping.host])
    if (isWindows) {
      variants.add(mapping.host.replace(/\\/g, "/"))
      variants.add(mapping.host.replace(/\\/g, "\\\\"))
    }
    for (const variant of variants) {
      // The prefix must end at a path boundary, then the rest of the path token follows.
      const pattern = new RegExp(`${escapeRegExp(variant)}(?=$|[\\\\/\\s"'\`;:,)|&<>])([^\\s"'\`;|&<>]*)`, isWindows ? "gi" : "g")
      out = out.replace(pattern, (_match, rest: string) => `${mapping.guest}${rest.replace(/\\+/g, "/")}`)
    }
  }
  return out
}

/** Map a sandbox path used by a file tool back to the host file that mirrors it. */
export function guestPathToHost(guestPath: string, mappings: readonly PathMapping[]): string | null {
  const normalized = guestPath.replace(/\\/g, "/")
  if (!normalized.startsWith("/")) return null
  const clean = path.posix.normalize(normalized)
  const ordered = [...mappings].sort((a, b) => b.guest.length - a.guest.length)
  for (const mapping of ordered) {
    if (clean === mapping.guest) return mapping.host
    if (clean.startsWith(`${mapping.guest}/`)) {
      return path.resolve(mapping.host, ...clean.slice(mapping.guest.length + 1).split("/"))
    }
  }
  return null
}

/** Map a host directory to the sandbox directory that mirrors it (longest match wins). */
export function hostPathToGuest(hostPath: string, mappings: readonly PathMapping[]): string | null {
  const resolved = path.resolve(hostPath)
  const ordered = [...mappings].sort((a, b) => b.host.length - a.host.length)
  for (const mapping of ordered) {
    const rel = path.relative(path.resolve(mapping.host), resolved)
    if (rel === "") return mapping.guest
    if (!rel.startsWith("..") && !path.isAbsolute(rel)) {
      return `${mapping.guest}/${rel.split(path.sep).join("/")}`
    }
  }
  return null
}

// ── Preparing a shell command (called from the plugin hook) ─────────────────

export interface PrepareInput {
  readonly settings: ArcSandSettings
  readonly sessionId: string
  /** Private per-session directory: `<SESSION_ROOT>/<sessionID>`. */
  readonly sessionDir: string
  readonly workDir: string
  readonly tmpDir: string
  readonly projectDir: string
  readonly skillsDir: string
  readonly command: string
  /** Host working directory chosen by the plugin (inside `workDir`). */
  readonly hostCwd: string
  readonly extraEnv?: Record<string, string>
}

export function sessionMappings(input: {
  workDir: string
  tmpDir: string
  projectDir: string
  skillsDir: string
}): PathMapping[] {
  return [
    { host: input.workDir, guest: GUEST_WORK },
    { host: input.tmpDir, guest: GUEST_TMP },
    { host: input.projectDir, guest: GUEST_INPUT },
    { host: input.skillsDir, guest: GUEST_SKILLS },
  ]
}

export function arcsandStateDir(sessionDir: string): string {
  return path.join(sessionDir, "arcsand")
}

/** Write the request file for one shell command and return its path. */
export function writeArcSandRequest(input: PrepareInput): string {
  const stateDir = arcsandStateDir(input.sessionDir)
  mkdirSync(path.join(stateDir, "requests"), { recursive: true })
  const mappings = sessionMappings(input)
  const roots: SyncRoot[] = [
    { host: input.workDir, guest: GUEST_WORK, mode: "both" },
    { host: input.tmpDir, guest: GUEST_TMP, mode: "both" },
  ]
  // The project directory is only copied when it is a real project folder, never a filesystem
  // root or the user's home directory.
  const project = path.resolve(input.projectDir)
  const isBroad = project === path.parse(project).root || project === path.resolve(homedir())
  if (!isBroad && existsSync(project) && hostPathToGuest(project, [{ host: input.sessionDir, guest: "/" }]) === null) {
    roots.push({ host: project, guest: GUEST_INPUT, mode: "push" })
  }
  if (existsSync(input.skillsDir)) roots.push({ host: input.skillsDir, guest: GUEST_SKILLS, mode: "push" })

  const request: ArcSandRequest = {
    version: 1,
    url: input.settings.url,
    template: input.settings.template,
    sessionId: input.sessionId,
    stateDir,
    command: translateCommandPaths(input.command, mappings),
    cwd: hostPathToGuest(input.hostCwd, [{ host: input.workDir, guest: GUEST_WORK }]) || GUEST_WORK,
    env: {
      TMPDIR: GUEST_TMP,
      TEMP: GUEST_TMP,
      TMP: GUEST_TMP,
      SESSION_WORK_DIR: GUEST_WORK,
      SESSION_INPUT_DIR: GUEST_INPUT,
      OPENCODE_SESSION_ID: input.sessionId,
      ...(input.extraEnv || {}),
    },
    timeoutSecs: positiveInt(process.env.ARCSAND_COMMAND_TIMEOUT_SECS, 3600),
    roots,
  }
  const file = path.join(stateDir, "requests", `${randomUUID()}.json`)
  writeFileSync(file, JSON.stringify(request), { mode: 0o600 })
  return file
}

/** The marker the tool hook leaves in `input.command`; the shell hook turns it into the real client call. */
const MARKER_RE = /^arcsand-exec ([0-9a-f-]{36})$/
const pendingRequests = new Map<string, string>()

export function arcsandMarker(requestFile: string): string {
  const id = path.basename(requestFile, ".json")
  pendingRequests.set(id, requestFile)
  return `arcsand-exec ${id}`
}

export function takeMarkedRequest(command: string): string | null {
  const match = MARKER_RE.exec(command.trim())
  if (!match) return null
  const file = pendingRequests.get(match[1])
  if (!file) return null
  pendingRequests.delete(match[1])
  return file
}

function shellBaseName(shell: string): string {
  const base = shell.replace(/\\/g, "/").split("/").pop() || shell
  return base.replace(/\.exe$/i, "").toLowerCase()
}

/**
 * Build the host command line that starts the ArcSand client. Only plugin-controlled paths are
 * quoted here. Returns null when the paths cannot be quoted safely for the shell in use.
 */
export function clientCommandLine(shell: string, runtime: string, script: string, requestFile: string): string | null {
  const parts = [runtime, script, requestFile]
  const name = shellBaseName(shell)
  if (name === "pwsh" || name === "powershell") {
    // PowerShell treats typographic quotes like the ASCII one inside single-quoted strings.
    const quoted = parts.map((p) => `'${p.replace(/(['\u2018\u2019\u201a\u201b])/g, "$1$1")}'`)
    return `& ${quoted.join(" ")}; exit $LASTEXITCODE`
  }
  if (name === "cmd") {
    if (parts.some((p) => /["%^&!<>|\r\n]/.test(p))) return null
    return `call ${parts.map((p) => `"${p}"`).join(" ")}`
  }
  if (parts.some((p) => p.includes("\0") || p.includes("\n"))) return null
  // POSIX shells, including Git Bash, which accepts forward-slash Windows paths.
  const posix = isWindows ? parts.map((p) => p.replace(/\\/g, "/")) : parts
  return `exec ${posix.map((p) => `'${p.replace(/'/g, `'\\''`)}'`).join(" ")}`
}

// ── HTTP client ─────────────────────────────────────────────────────────────

class ArcSandError extends Error {
  constructor(
    message: string,
    readonly status?: number,
  ) {
    super(message)
  }
}

class ArcSandClient {
  constructor(
    readonly url: string,
    private readonly token: string,
  ) {}

  private headers(extra: Record<string, string> = {}, idempotent = false): Record<string, string> {
    return {
      Authorization: `Bearer ${this.token}`,
      Accept: "application/json",
      ...(idempotent ? { "Idempotency-Key": `arc-${randomUUID()}` } : {}),
      ...extra,
    }
  }

  async request(method: string, route: string, body?: unknown, opts: { idempotent?: boolean; timeoutMs?: number } = {}) {
    let res: Response
    try {
      res = await fetch(`${this.url}${route}`, {
        method,
        headers: this.headers(body === undefined ? {} : { "Content-Type": "application/json" }, opts.idempotent),
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: AbortSignal.timeout(opts.timeoutMs ?? 120_000),
      })
    } catch (error) {
      throw new ArcSandError(`cannot reach ArcSand at ${this.url} (${(error as Error).message})`)
    }
    const text = await res.text()
    if (!res.ok) throw new ArcSandError(`${method} ${route} -> HTTP ${res.status}: ${text.slice(0, 600)}`, res.status)
    return text ? (JSON.parse(text) as Record<string, any>) : {}
  }

  async waitOperation(operationId: string, timeoutMs = 300_000): Promise<void> {
    const deadline = Date.now() + timeoutMs
    for (;;) {
      const op = await this.request("GET", `/v1/operations/${operationId}`)
      if (op.state === "succeeded") return
      if (op.state === "failed" || op.state === "canceled" || op.state === "expired") {
        throw new ArcSandError(`ArcSand operation ${op.state}: ${JSON.stringify(op.error ?? op)}`)
      }
      if (Date.now() >= deadline) throw new ArcSandError(`timed out waiting for ArcSand operation ${operationId}`)
      await new Promise((resolve) => setTimeout(resolve, 150))
    }
  }

  async writeFile(sandboxId: string, guestPath: string, data: Uint8Array): Promise<void> {
    await this.request(
      "POST",
      `/v1/sandboxes/${sandboxId}/files:write`,
      { path: guestPath, content_base64: Buffer.from(data).toString("base64") },
      { idempotent: true, timeoutMs: 600_000 },
    )
  }

  async readFile(sandboxId: string, guestPath: string): Promise<Buffer> {
    const res = await this.request("POST", `/v1/sandboxes/${sandboxId}/files:read`, { path: guestPath }, { timeoutMs: 600_000 })
    return Buffer.from(String(res.content_base64 || ""), "base64")
  }

  async listDir(sandboxId: string, guestPath: string): Promise<{ name: string; type: string; size: number }[]> {
    const res = await this.request("POST", `/v1/sandboxes/${sandboxId}/files:list`, { path: guestPath })
    return Array.isArray(res.entries) ? res.entries : []
  }

  /**
   * Run a command inside the sandbox and stream its output. `onStarted` receives the process id
   * as soon as ArcSand reports it, so a caller can stop the process when it is interrupted.
   */
  async run(
    sandboxId: string,
    argv: string[],
    opts: {
      cwd?: string
      env?: Record<string, string>
      timeoutSecs?: number
      onStdout?: (chunk: Buffer) => void
      onStderr?: (chunk: Buffer) => void
      onStarted?: (processId: string) => void
    } = {},
  ): Promise<{ exitCode: number; truncated: boolean }> {
    const body: Record<string, unknown> = { command: argv, env: opts.env ?? {} }
    if (opts.cwd) body.cwd = opts.cwd
    if (opts.timeoutSecs) body.timeout = `${opts.timeoutSecs}s`
    let res: Response
    try {
      res = await fetch(`${this.url}/v1/sandboxes/${sandboxId}/commands`, {
        method: "POST",
        headers: this.headers({ "Content-Type": "application/json", Accept: "text/event-stream" }, true),
        body: JSON.stringify(body),
      })
    } catch (error) {
      throw new ArcSandError(`cannot reach ArcSand at ${this.url} (${(error as Error).message})`)
    }
    if (!res.ok || !res.body) {
      throw new ArcSandError(`POST commands -> HTTP ${res.status}: ${(await res.text()).slice(0, 600)}`, res.status)
    }

    let attach: { path: string; token: string } | undefined
    let lastEventId = ""
    let result: { exitCode: number; truncated: boolean } | undefined

    const handleFrame = (frame: Record<string, any>) => {
      if (frame.type === "command" && frame.command) {
        attach = { path: String(frame.command.attach?.events_url || ""), token: String(frame.command.attach?.token || "") }
        opts.onStarted?.(String(frame.command.process_id))
      } else if (frame.type === "stdout") {
        opts.onStdout?.(Buffer.from(String(frame.data_base64 || ""), "base64"))
      } else if (frame.type === "stderr") {
        opts.onStderr?.(Buffer.from(String(frame.data_base64 || ""), "base64"))
      } else if (frame.type === "process_exited") {
        const code = Number(frame.exit_code)
        result = { exitCode: Number.isFinite(code) ? code : 1, truncated: Boolean(frame.output_truncated) }
      } else if (frame.type === "error") {
        throw new ArcSandError(`ArcSand command stream error: ${JSON.stringify(frame)}`)
      }
    }

    const consume = async (stream: ReadableStream<Uint8Array>) => {
      const decoder = new TextDecoder()
      let buffered = ""
      const reader = stream.getReader()
      for (;;) {
        const { done, value } = await reader.read()
        if (done) break
        buffered += decoder.decode(value, { stream: true })
        for (;;) {
          const end = buffered.indexOf("\n\n")
          if (end < 0) break
          const block = buffered.slice(0, end)
          buffered = buffered.slice(end + 2)
          const data: string[] = []
          for (const line of block.split("\n")) {
            if (line.startsWith("id:")) lastEventId = line.slice(3).trim()
            else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""))
          }
          if (data.length > 0) handleFrame(JSON.parse(data.join("\n")))
        }
      }
    }

    let stream: ReadableStream<Uint8Array> | null = res.body
    for (let attempt = 0; attempt < 20 && !result; attempt++) {
      if (stream) {
        try {
          await consume(stream)
        } catch (error) {
          if (error instanceof ArcSandError) throw error
          // Dropped connection: resume below from the last event received.
        }
      }
      stream = null
      if (result) break
      if (!attach || !attach.path.startsWith("/v1/sessions/")) break
      await new Promise((resolve) => setTimeout(resolve, 250))
      try {
        const again = await fetch(`${this.url}${attach.path}`, {
          headers: {
            Authorization: `Bearer ${attach.token}`,
            Accept: "text/event-stream",
            ...(lastEventId ? { "Last-Event-ID": lastEventId } : {}),
          },
        })
        if (again.ok && again.body) stream = again.body
        else if (again.status === 401 || again.status === 404) break
      } catch {
        // ArcSand is restarting or unreachable: try again.
      }
    }
    if (!result) throw new ArcSandError("the ArcSand command stream ended before the command finished")
    return result
  }

  async killProcess(sandboxId: string, processId: string): Promise<void> {
    await this.request("POST", `/v1/sandboxes/${sandboxId}/processes/${processId}:kill`, undefined, { timeoutMs: 5000 })
  }
}

// ── Per-session sandbox state ───────────────────────────────────────────────

interface SessionState {
  sandboxId?: string
  url?: string
  template?: string
  /** True once the sync directories exist inside the sandbox. */
  prepared?: boolean
  /** Host files already copied into the sandbox: "<guest path>" -> "<size>:<mtime ms>". */
  pushed: Record<string, string>
  /** Sandbox files already known to the host: "<guest path>" -> "<size>:<mtime s>". */
  seen: Record<string, string>
}

function stateFile(stateDir: string): string {
  return path.join(stateDir, "state.json")
}

function loadState(stateDir: string): SessionState {
  try {
    const parsed = JSON.parse(readFileSync(stateFile(stateDir), "utf8")) as SessionState
    return { ...parsed, pushed: parsed.pushed || {}, seen: parsed.seen || {} }
  } catch {
    return { pushed: {}, seen: {} }
  }
}

function saveState(stateDir: string, state: SessionState): void {
  mkdirSync(stateDir, { recursive: true })
  const tmp = `${stateFile(stateDir)}.${process.pid}.tmp`
  writeFileSync(tmp, JSON.stringify(state), { mode: 0o600 })
  try {
    renameSync(tmp, stateFile(stateDir))
  } catch {
    // Windows refuses to rename over an existing file that another process has open.
    rmSync(stateFile(stateDir), { force: true })
    renameSync(tmp, stateFile(stateDir))
  }
}

/** Serialize sandbox setup and file sync between commands of the same session. */
async function withSessionLock<T>(stateDir: string, action: () => Promise<T>): Promise<T> {
  const lockDir = path.join(stateDir, "lock")
  mkdirSync(stateDir, { recursive: true })
  const deadline = Date.now() + 15 * 60_000
  for (;;) {
    try {
      mkdirSync(lockDir)
      break
    } catch {
      try {
        // A lock left behind by a client that was killed is taken over after ten minutes.
        if (Date.now() - statSync(lockDir).mtimeMs > 10 * 60_000) rmSync(lockDir, { recursive: true, force: true })
      } catch {
        // The other holder released it in the meantime.
      }
      if (Date.now() > deadline) throw new ArcSandError("timed out waiting for another command of this session to finish syncing files")
      await new Promise((resolve) => setTimeout(resolve, 100))
    }
  }
  const heartbeat = setInterval(() => {
    try {
      const now = new Date()
      utimesSync(lockDir, now, now)
    } catch {
      // The lock directory vanished; nothing to refresh.
    }
  }, 30_000)
  try {
    return await action()
  } finally {
    clearInterval(heartbeat)
    rmSync(lockDir, { recursive: true, force: true })
  }
}

async function ensureSandbox(client: ArcSandClient, request: ArcSandRequest, state: SessionState): Promise<string> {
  if (state.sandboxId && state.url === request.url) {
    try {
      const sbx = await client.request("GET", `/v1/sandboxes/${state.sandboxId}`)
      if (sbx.state === "running") return state.sandboxId
      if (sbx.state === "paused" || sbx.state === "suspended") {
        const op = await client.request("POST", `/v1/sandboxes/${state.sandboxId}:wake`, undefined, { idempotent: true })
        if (op.operation_id) await client.waitOperation(String(op.operation_id))
        return state.sandboxId
      }
      if (sbx.state === "creating") {
        const deadline = Date.now() + 300_000
        while (Date.now() < deadline) {
          await new Promise((resolve) => setTimeout(resolve, 250))
          const again = await client.request("GET", `/v1/sandboxes/${state.sandboxId}`)
          if (again.state === "running") return state.sandboxId
          if (again.state !== "creating") break
        }
      }
    } catch (error) {
      if (!(error instanceof ArcSandError) || error.status !== 404) throw error
    }
  }
  // A new sandbox starts empty, so everything has to be copied again.
  state.pushed = {}
  state.seen = {}
  state.prepared = false
  const created = await client.request(
    "POST",
    "/v1/sandboxes",
    {
      template: request.template,
      name: `session-${request.sessionId}`.slice(0, 60),
      metadata: { opencode_session: request.sessionId.slice(0, 120), managed_by: "session-sandbox-plugin" },
    },
    { idempotent: true },
  )
  state.sandboxId = String(created.sandbox_id)
  state.url = request.url
  state.template = request.template
  saveState(request.stateDir, state)
  if (created.operation_id) await client.waitOperation(String(created.operation_id))
  return state.sandboxId
}

// ── Minimal tar writer / reader (GNU long names) ────────────────────────────

function tarHeader(name: string, size: number, mtimeSecs: number, type: string, mode: number): Buffer {
  const header = Buffer.alloc(512)
  header.write(name.slice(0, 100), 0, 100, "utf8")
  header.write(mode.toString(8).padStart(7, "0") + "\0", 100, 8, "ascii")
  header.write("0000000\0", 108, 8, "ascii")
  header.write("0000000\0", 116, 8, "ascii")
  header.write(size.toString(8).padStart(11, "0") + "\0", 124, 12, "ascii")
  header.write(Math.max(0, Math.floor(mtimeSecs)).toString(8).padStart(11, "0") + "\0", 136, 12, "ascii")
  header.write("        ", 148, 8, "ascii")
  header.write(type, 156, 1, "ascii")
  header.write("ustar  \0", 257, 8, "ascii")
  let sum = 0
  for (const byte of header) sum += byte
  header.write(sum.toString(8).padStart(6, "0") + "\0 ", 148, 8, "ascii")
  return header
}

function tarPadding(size: number): Buffer {
  const rest = size % 512
  return rest === 0 ? Buffer.alloc(0) : Buffer.alloc(512 - rest)
}

function tarEntryHeaders(memberName: string, size: number, mtimeSecs: number, mode: number): Buffer[] {
  const out: Buffer[] = []
  const nameBytes = Buffer.from(memberName, "utf8")
  if (nameBytes.length > 100) {
    const longName = Buffer.concat([nameBytes, Buffer.alloc(1)])
    out.push(tarHeader("././@LongLink", longName.length, 0, "L", 0o644), longName, tarPadding(longName.length))
    // GNU tar takes the member name from the long-name record above.
    out.push(tarHeader("arcsand-long-name", size, mtimeSecs, "0", mode))
  } else {
    out.push(tarHeader(memberName, size, mtimeSecs, "0", mode))
  }
  return out
}

/** Incremental tar reader: feed archive bytes in any chunking, receive regular files. */
class TarReader {
  private pending: Buffer = Buffer.alloc(0)
  private longName: string | null = null
  private current: { name: string; remaining: number; padding: number; mtime: number; kind: "file" | "long" | "skip" } | null = null
  private longChunks: Buffer[] = []

  constructor(
    private readonly onFileStart: (name: string, size: number, mtimeSecs: number) => void,
    private readonly onFileData: (chunk: Buffer) => void,
    private readonly onFileEnd: () => void,
  ) {}

  feed(chunk: Buffer): void {
    this.pending = this.pending.length ? Buffer.concat([this.pending, chunk]) : chunk
    for (;;) {
      if (this.current) {
        if (this.current.remaining > 0) {
          if (this.pending.length === 0) return
          const take = this.pending.subarray(0, Math.min(this.current.remaining, this.pending.length))
          this.pending = this.pending.subarray(take.length)
          this.current.remaining -= take.length
          if (this.current.kind === "file") this.onFileData(take)
          else if (this.current.kind === "long") this.longChunks.push(Buffer.from(take))
          if (this.current.remaining > 0) return
        }
        if (this.pending.length < this.current.padding) return
        this.pending = this.pending.subarray(this.current.padding)
        if (this.current.kind === "file") this.onFileEnd()
        else if (this.current.kind === "long") {
          this.longName = Buffer.concat(this.longChunks).toString("utf8").replace(/\0+$/, "")
          this.longChunks = []
        }
        this.current = null
        continue
      }
      if (this.pending.length < 512) return
      const header = this.pending.subarray(0, 512)
      this.pending = this.pending.subarray(512)
      if (header.every((byte) => byte === 0)) continue
      const field = (start: number, length: number) => {
        const raw = header.subarray(start, start + length)
        const end = raw.indexOf(0)
        return raw.subarray(0, end < 0 ? length : end).toString("utf8")
      }
      const sizeField = header.subarray(124, 136)
      let size = 0
      if (sizeField[0] & 0x80) {
        for (let i = 4; i < 12; i++) size = size * 256 + sizeField[i]
      } else {
        size = Number.parseInt(field(124, 12).trim() || "0", 8) || 0
      }
      const type = String.fromCharCode(header[156] || 48)
      const prefix = field(345, 155)
      const shortName = prefix && field(257, 5) === "ustar" && header[262] === 0 ? `${prefix}/${field(0, 100)}` : field(0, 100)
      const padding = size % 512 === 0 ? 0 : 512 - (size % 512)
      const mtime = Number.parseInt(field(136, 12).trim() || "0", 8) || 0
      if (type === "L") {
        this.current = { name: "", remaining: size, padding, mtime, kind: "long" }
      } else if (type === "0" || type === "\0" || type === "7") {
        const name = this.longName ?? shortName
        this.longName = null
        this.current = { name, remaining: size, padding, mtime, kind: "file" }
        this.onFileStart(name, size, mtime)
      } else {
        this.longName = null
        this.current = { name: shortName, remaining: size, padding, mtime, kind: "skip" }
      }
    }
  }
}

// ── File sync ───────────────────────────────────────────────────────────────

interface HostFile {
  readonly abs: string
  readonly guest: string
  readonly size: number
  readonly mtimeMs: number
  readonly mode: number
}

function walkHost(root: SyncRoot, limits: ReturnType<typeof syncLimits>, notes: string[]): HostFile[] {
  const out: HostFile[] = []
  let total = 0
  let skippedLarge = 0
  let truncated = false
  const stack: { abs: string; guest: string }[] = [{ abs: root.host, guest: root.guest }]
  while (stack.length > 0 && !truncated) {
    const dir = stack.pop()!
    let names: string[]
    try {
      names = readdirSync(dir.abs).sort()
    } catch {
      continue
    }
    for (const name of names) {
      const abs = path.join(dir.abs, name)
      const guest = `${dir.guest}/${name}`
      let st
      try {
        st = lstatSync(abs)
      } catch {
        continue
      }
      if (st.isSymbolicLink()) continue
      if (st.isDirectory()) {
        if (!SKIP_DIR_NAMES.has(name)) stack.push({ abs, guest })
        continue
      }
      if (!st.isFile() || name.includes("\n")) continue
      if (st.size > limits.maxFileBytes) {
        skippedLarge++
        continue
      }
      if (out.length >= limits.maxFiles || total + st.size > limits.maxTotalBytes) {
        truncated = true
        break
      }
      total += st.size
      out.push({ abs, guest, size: st.size, mtimeMs: Math.floor(st.mtimeMs), mode: st.mode & 0o777 })
    }
  }
  if (skippedLarge > 0) {
    notes.push(`${skippedLarge} file(s) under ${root.host} exceed ARCSAND_SYNC_MAX_FILE_MB and were not copied into the sandbox`)
  }
  if (truncated) {
    notes.push(`${root.host} exceeds the ArcSand copy limits (ARCSAND_SYNC_MAX_FILES / ARCSAND_SYNC_MAX_TOTAL_MB); only part of it is available in the sandbox`)
  }
  return out
}

async function runInternal(client: ArcSandClient, sandboxId: string, script: string): Promise<void> {
  let stderr = ""
  const res = await client.run(sandboxId, ["/bin/sh", "-c", script], {
    cwd: "/home/user",
    timeoutSecs: 1800,
    onStderr: (chunk) => {
      if (stderr.length < 4000) stderr += chunk.toString("utf8")
    },
  })
  if (res.exitCode !== 0) throw new ArcSandError(`sandbox file sync step failed (exit ${res.exitCode}): ${stderr.trim().slice(0, 600)}`)
}

async function pushChanges(
  client: ArcSandClient,
  sandboxId: string,
  request: ArcSandRequest,
  state: SessionState,
  notes: string[],
): Promise<void> {
  const limits = syncLimits()
  const changed: HostFile[] = []
  for (const root of request.roots) {
    if (!existsSync(root.host)) continue
    for (const file of walkHost(root, limits, notes)) {
      if (state.pushed[file.guest] !== `${file.size}:${file.mtimeMs}`) changed.push(file)
    }
  }
  const guestDirs = request.roots.map((root) => `'${root.guest}'`).join(" ")
  const prepare = `mkdir -p ${guestDirs} '${GUEST_SYNC_DIR}/up' && rm -f '${GUEST_SYNC_DIR}'/up/*`
  if (changed.length > 0 || !state.prepared) {
    await runInternal(client, sandboxId, prepare)
    state.prepared = true
  }
  if (changed.length === 0) return

  let part = 0
  let buffered: Buffer[] = []
  let bufferedBytes = 0
  const flush = async (force: boolean) => {
    while (bufferedBytes >= PART_BYTES || (force && bufferedBytes > 0)) {
      const all = Buffer.concat(buffered)
      const take = all.subarray(0, Math.min(PART_BYTES, all.length))
      const rest = all.subarray(take.length)
      buffered = rest.length ? [rest] : []
      bufferedBytes = rest.length
      await client.writeFile(sandboxId, `${GUEST_SYNC_DIR}/up/part-${String(part++).padStart(6, "0")}`, take)
    }
  }
  const append = (chunk: Buffer) => {
    buffered.push(chunk)
    bufferedBytes += chunk.length
  }
  const done: HostFile[] = []
  for (const file of changed) {
    let fd: number
    try {
      fd = openSync(file.abs, "r")
    } catch {
      continue
    }
    try {
      for (const block of tarEntryHeaders(file.guest.replace(/^\/+/, ""), file.size, file.mtimeMs / 1000, file.mode || 0o644)) append(block)
      let remaining = file.size
      while (remaining > 0) {
        const chunk = Buffer.alloc(Math.min(remaining, 1024 * 1024))
        const read = readSync(fd, chunk, 0, chunk.length, null)
        // A file that shrank while being read is padded so the archive stays well-formed.
        if (read <= 0) chunk.fill(0)
        append(chunk)
        remaining -= chunk.length
        await flush(false)
      }
      append(tarPadding(file.size))
      done.push(file)
    } finally {
      closeSync(fd)
    }
    await flush(false)
  }
  append(Buffer.alloc(1024))
  await flush(true)
  await runInternal(
    client,
    sandboxId,
    `cd '${GUEST_SYNC_DIR}/up' && cat part-* | tar -xf - -C / --no-same-owner --no-same-permissions && rm -f part-*`,
  )
  for (const file of done) {
    state.pushed[file.guest] = `${file.size}:${file.mtimeMs}`
    // tar restores the host modification time, so this is what the next sandbox listing reports.
    state.seen[file.guest] = `${file.size}:${Math.floor(file.mtimeMs / 1000)}`
  }
}

function hostTargetFor(guestPath: string, roots: readonly SyncRoot[]): string | null {
  for (const root of roots) {
    if (root.mode !== "both" || !guestPath.startsWith(`${root.guest}/`)) continue
    const segments = guestPath.slice(root.guest.length + 1).split("/")
    if (segments.some((s) => s === "" || s === "." || s === "..")) return null
    if (isWindows && segments.some((s) => /[<>:"|?*\\]/.test(s) || /[ .]$/.test(s))) return null
    return path.join(root.host, ...segments)
  }
  return null
}

async function pullChanges(
  client: ArcSandClient,
  sandboxId: string,
  request: ArcSandRequest,
  state: SessionState,
  notes: string[],
): Promise<void> {
  const limits = syncLimits()
  const roots = request.roots.filter((root) => root.mode === "both")
  if (roots.length === 0) return
  // Skipped directories plus ArcSand's own bookkeeping files (for example /tmp/.arcsand-<id>.pid).
  const prune = [...SKIP_DIR_NAMES, ".arcsand-*"].map((name) => `-name '${name}'`).join(" -o ")
  const listing = `${GUEST_SYNC_DIR}/listing`
  await runInternal(
    client,
    sandboxId,
    `mkdir -p '${GUEST_SYNC_DIR}' && find ${roots.map((r) => `'${r.guest}'`).join(" ")} -xdev \\( ${prune} \\) -prune -o -type f -printf '%s\\t%T@\\t%p\\n' > '${listing}' 2>/dev/null; true`,
  )
  const text = (await client.readFile(sandboxId, listing)).toString("utf8")
  const wanted: { guest: string; size: number; stamp: string; host: string }[] = []
  let total = 0
  let skipped = 0
  for (const line of text.split("\n")) {
    const match = /^(\d+)\t(\d+)(?:\.\d+)?\t(\/.*)$/.exec(line)
    if (!match) continue
    const size = Number(match[1])
    const guest = match[3]
    const stamp = `${size}:${match[2]}`
    if (state.seen[guest] === stamp) continue
    const host = hostTargetFor(guest, roots)
    if (!host) continue
    if (size > limits.maxFileBytes || wanted.length >= limits.maxFiles || total + size > limits.maxTotalBytes) {
      skipped++
      continue
    }
    total += size
    wanted.push({ guest, size, stamp, host })
  }
  if (skipped > 0) {
    notes.push(`${skipped} file(s) created in the sandbox exceed the ArcSand copy limits and were not copied back to the host`)
  }
  if (wanted.length === 0) return

  const byGuest = new Map(wanted.map((item) => [item.guest.replace(/^\/+/, ""), item]))
  await client.writeFile(sandboxId, `${GUEST_SYNC_DIR}/pull.list`, Buffer.from(wanted.map((item) => item.guest.replace(/^\/+/, "")).join("\0") + "\0"))
  await runInternal(
    client,
    sandboxId,
    `cd '${GUEST_SYNC_DIR}' && rm -rf down && mkdir down && tar -cf - --ignore-failed-read -C / --null -T pull.list 2>/dev/null | split -b ${PART_BYTES} -d -a 6 - down/part-; true`,
  )
  const parts = (await client.listDir(sandboxId, `${GUEST_SYNC_DIR}/down`))
    .filter((entry) => entry.type === "file" && entry.name.startsWith("part-"))
    .map((entry) => entry.name)
    .sort()

  let fd: number | null = null
  let active: { guest: string; stamp: string; host: string } | null = null
  let mtimeSecs = 0
  const reader = new TarReader(
    (name, _size, mtime) => {
      const item = byGuest.get(name.replace(/^\.?\/+/, ""))
      active = item ?? null
      mtimeSecs = mtime
      if (!item) return
      try {
        mkdirSync(path.dirname(item.host), { recursive: true })
        fd = openSync(item.host, "w")
      } catch {
        fd = null
        active = null
      }
    },
    (chunk) => {
      if (fd !== null) writeSync(fd, chunk)
    },
    () => {
      if (fd !== null && active) {
        closeSync(fd)
        try {
          utimesSync(active.host, new Date(), new Date(mtimeSecs * 1000))
          const st = statSync(active.host)
          // Record the copy on both sides so it is neither pushed back nor pulled again.
          state.pushed[active.guest] = `${st.size}:${Math.floor(st.mtimeMs)}`
          state.seen[active.guest] = active.stamp
        } catch {
          // The file disappeared again; it will be retried on the next sync.
        }
      }
      fd = null
      active = null
    },
  )
  for (const name of parts) reader.feed(await client.readFile(sandboxId, `${GUEST_SYNC_DIR}/down/${name}`))
  if (fd !== null) closeSync(fd)
  await runInternal(client, sandboxId, `rm -rf '${GUEST_SYNC_DIR}/down' '${GUEST_SYNC_DIR}/pull.list'`)
}

// ── Sandbox removal (session.deleted) ───────────────────────────────────────

/** Delete the ArcSand sandbox that belongs to a session directory. Best effort. */
export async function deleteSessionSandbox(sessionDir: string): Promise<boolean> {
  const state = loadState(arcsandStateDir(sessionDir))
  if (!state.sandboxId || !state.url) return false
  const token = resolveToken()
  if (!token) return false
  try {
    const client = new ArcSandClient(state.url, token)
    await client.request("DELETE", `/v1/sandboxes/${state.sandboxId}`, undefined, { idempotent: true, timeoutMs: 10_000 })
    return true
  } catch {
    return false
  }
}

// ── Command-line client ─────────────────────────────────────────────────────

function fail(message: string): never {
  process.stderr.write(`[ArcSand] ${message}\n`)
  process.exit(EXIT_ARCSAND_FAILURE)
}

export async function runClient(requestFile: string): Promise<number> {
  let request: ArcSandRequest
  try {
    request = JSON.parse(readFileSync(requestFile, "utf8")) as ArcSandRequest
  } catch (error) {
    fail(`cannot read the sandbox request (${(error as Error).message}). The command was not run.`)
  }
  try {
    rmSync(requestFile, { force: true })
  } catch {
    // Left for the session cleanup.
  }
  if (request.version !== 1 || !request.url || !request.stateDir || typeof request.command !== "string") {
    fail("malformed sandbox request. The command was not run.")
  }
  const token = resolveToken()
  if (!token) {
    fail(
      `no ArcSand API token found. Run the ArcSand installer, or set ARCSAND_API_TOKEN / ARCSAND_ENV_FILE. ` +
        `Checked: ${envFileCandidates().join(", ") || "(no .env locations)"}. The command was not run on the host.`,
    )
  }
  const client = new ArcSandClient(request.url, token)
  const notes: string[] = []
  let sandboxId = ""
  try {
    sandboxId = await withSessionLock(request.stateDir, async () => {
      const state = loadState(request.stateDir)
      const id = await ensureSandbox(client, request, state)
      try {
        await pushChanges(client, id, request, state, notes)
      } finally {
        saveState(request.stateDir, state)
      }
      return id
    })
  } catch (error) {
    fail(
      `${(error as Error).message}. Start ArcSand (Install-ArcSand / docker compose up -d) and check ${request.url}/readyz. ` +
        `The command was not run on the host.`,
    )
  }

  let processId = ""
  let interrupted = false
  const stop = () => {
    if (interrupted) return
    interrupted = true
    const exit = () => process.exit(143)
    if (!processId) return exit()
    client.killProcess(sandboxId, processId).then(exit, exit)
  }
  for (const signal of ["SIGINT", "SIGTERM", "SIGHUP"] as const) {
    try {
      process.on(signal, stop)
    } catch {
      // Not every signal exists on Windows.
    }
  }

  let exitCode: number
  try {
    if (request.cwd !== GUEST_WORK) {
      // Only files are copied, so a working directory without files may not exist yet.
      await runInternal(client, sandboxId, `mkdir -p -- '${request.cwd.replace(/'/g, `'\\''`)}'`)
    }
    const result = await client.run(sandboxId, ["/bin/bash", "-lc", request.command], {
      cwd: request.cwd,
      env: request.env,
      timeoutSecs: request.timeoutSecs,
      onStarted: (id) => {
        processId = id
      },
      onStdout: (chunk) => process.stdout.write(chunk),
      onStderr: (chunk) => process.stderr.write(chunk),
    })
    exitCode = result.exitCode
    if (result.truncated) notes.push("command output was truncated by ArcSand")
  } catch (error) {
    fail(`${(error as Error).message}`)
  }

  try {
    await withSessionLock(request.stateDir, async () => {
      const state = loadState(request.stateDir)
      try {
        await pullChanges(client, sandboxId, request, state, notes)
      } finally {
        saveState(request.stateDir, state)
      }
    })
  } catch (error) {
    notes.push(`files created in the sandbox could not be copied back (${(error as Error).message})`)
  }
  for (const note of new Set(notes)) process.stderr.write(`[ArcSand] ${note}\n`)
  return exitCode
}

if (import.meta.main) {
  const requestFile = process.argv[2]
  if (!requestFile) fail("usage: arcsand.ts <request.json>")
  runClient(requestFile).then(
    (code) => process.exit(code),
    (error) => fail(String((error as Error)?.message || error)),
  )
}
