/**
 * OpenCode V2 Official Server Plugin: Per-Session Sandbox Isolation
 *
 * Official OpenCode V2 Plugin APIs used:
 *   - Plugin.define (https://opencode.ai/docs/build/plugins/server/)
 *   - ctx.location.directory (active project directory for this plugin instance)
 *   - ctx.tool.transform (removes cross-session opencode_session_* tools in v2.6+)
 *   - ctx.tool.hook("execute.before")
 *   - ctx.event.subscribe({ types: ["session.deleted"] })
 *
 * What this plugin guarantees across multiple chats in one OpenCode instance
 * (Web UI, Desktop App, TUI, or `opencode serve`):
 *   1. Every chat (sessionID) gets its own private writable workspace:
 *        <SESSION_ROOT>/<sessionID>/work
 *        <SESSION_ROOT>/<sessionID>/ovlwork
 *        <SESSION_ROOT>/<sessionID>/tmp
 *        <SESSION_ROOT>/<sessionID>/home
 *   2. On Linux / WSL2 hosts where Bubblewrap (`bwrap`) is available (default ON,
 *      set OPENCODE_SESSION_BWRAP=0 to disable), every `shell` command runs inside
 *      a fresh per-session Bubblewrap namespace with:
 *        - Private writable /tmp (<session>/tmp)
 *        - Copy-on-write overlay (`--overlay-src` + `--overlay`) on the active
 *          project directory (`ctx.location.directory`), when supported by the
 *          kernel: all project/evidence files are visible read-only on Turn 1,
 *          and every write lands strictly in this session's private `work/`
 *          layer (never mutating host files and never visible to other chats).
 *          Falls back cleanly to `--ro-bind` + private `work/` on older kernels.
 *        - Read-only system binaries, read-only skills, and read-only OpenCode
 *          media blobs (so Web/Desktop uploads work on Turn 1)
 *        - Zero visibility of any other chat session's files or /tmp
 *   3. All `opencode_session_*` tools are removed via `ctx.tool.transform` so
 *      cross-session access stays blocked even in OpenCode v2.6+.
 *   4. All file tools (`read`, `write`, `edit`, `glob`, `grep`) are isolated:
 *        - Access to any other session's folder is blocked immediately.
 *        - Relative `write` / `edit` targets (and writes targeting the project
 *          directory) are routed into the active session's private `work/`
 *          directory so sessions never overwrite each other's files or evidence.
 *        - `/tmp/...` paths in `write` / `edit` / `read` (outside SESSION_ROOT
 *          and the active project directory) are routed to the session's private
 *          `tmp/` directory so file tools and `shell` share one private `/tmp`.
 *        - `read` checks the active session's `work/` first, then falls back
 *          to the project directory for read-only user input files.
 *   5. When a session is deleted (`session.deleted`), its private directory is removed.
 *   6. On hosts without Bubblewrap (native Windows and macOS) `shell` commands run inside the
 *      session's ArcSand sandbox (see `arcsand.ts`) instead of on the host:
 *        - ArcSand is used when ARCSAND_URL is set (the desktop app sets it when the bundled
 *          `sandbox/` folder is installed), or when a local ArcSand answers on
 *          http://127.0.0.1:8085/healthz on a non-Linux host.
 *        - With ARCSAND_URL set the plugin fails closed: if ArcSand cannot run the command it is
 *          NOT run on the host (opt out with ARCSAND_ALLOW_HOST_FALLBACK=1).
 *        - Bubblewrap stays the first choice wherever it works; set OPENCODE_SESSION_BWRAP=0 to
 *          use ArcSand on a Linux host.
 *      Uses ctx.shell.hook("create.before") to start the ArcSand client with the shell in use.
 */
import { Plugin } from "@opencode/plugin"
import { spawnSync } from "node:child_process"
import { chmodSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync } from "node:fs"
import { homedir } from "node:os"
import path from "node:path"
import { fileURLToPath } from "node:url"
import {
  arcsandHealthy,
  arcsandMarker,
  arcsandSettings,
  clientCommandLine,
  deleteSessionSandbox,
  guestPathToHost,
  sessionMappings,
  takeMarkedRequest,
  writeArcSandRequest,
} from "./arcsand.ts"

// ArcSand template used for this product's sessions (override with ARCSAND_TEMPLATE).
const ARCSAND_DEFAULT_TEMPLATE = "arcsand-cyber:latest"
// Non-secret host variables passed through to commands that run inside ArcSand.
const ARCSAND_FORWARD_ENV: readonly string[] = ["CYBERARC_CASE_ID", "CYBERARC_USER", "CYBERARC_ROLE", "CYBERARC_MODEL_VERSION", "CYBERARC_MODEL_SHA256"]
const ARCSAND_CLIENT = path.join(path.dirname(fileURLToPath(import.meta.url)), "arcsand.ts")

const MAX_AUTO_ATTACH_IMAGES = 3
const MAX_CLAUDE_PDF_PAGES = 15
const MAX_AUTO_ATTACH_BYTES = 4 * 1024 * 1024
const MAX_CLAUDE_TOTAL_BYTES = 12 * 1024 * 1024

function imageMimeFromPath(filePath: string): string | null {
  const ext = path.extname(filePath).toLowerCase()
  if (ext === ".jpg" || ext === ".jpeg") return "image/jpeg"
  if (ext === ".png") return "image/png"
  if (ext === ".webp") return "image/webp"
  if (ext === ".gif") return "image/gif"
  return null
}

function resolveSandboxHostPath(
  rawPath: string,
  dirs: SessionDirs,
  locationDir: string,
): string | null {
  const trimmed = rawPath.trim().replace(/^[`'"]+|[`'",;.)]+$/g, "")
  if (!trimmed) return null

  const candidates: string[] = []
  if (path.isAbsolute(trimmed)) {
    const resolved = path.resolve(trimmed)
    try {
      assertNotForeignSession(resolved, dirs.id)
    } catch {
      return null
    }
    if (
      (resolved === "/tmp" || resolved.startsWith("/tmp/")) &&
      !isInsideDir(resolved, SESSION_ROOT) &&
      !isInsideDir(resolved, locationDir)
    ) {
      candidates.push(path.resolve(dirs.tmp, path.relative("/tmp", resolved)))
    }
    if (isInsideDir(resolved, locationDir) && !isInsideDir(resolved, dirs.work)) {
      const rel = path.relative(locationDir, resolved)
      if (rel && rel !== ".") {
        candidates.push(path.resolve(dirs.work, rel))
      }
    }
    candidates.push(resolved)
  } else {
    candidates.push(path.resolve(dirs.work, trimmed))
    candidates.push(path.resolve(locationDir, trimmed))
  }

  for (const cand of candidates) {
    try {
      assertNotForeignSession(cand, dirs.id)
      if (existsSync(cand) && statSync(cand).isFile()) {
        return cand
      }
    } catch {
      // Skip invalid or unreadable candidates.
    }
  }
  return null
}

function collectClaudePdfCandidates(outputText: string): Array<{ pages: number; dir: string }> {
  const candidates: Array<{ pages: number; dir: string }> = []
  const seenDirs = new Set<string>()
  const addCandidate = (pages: number, dir: string) => {
    const cleanDir = dir.trim()
    if (!cleanDir || !Number.isFinite(pages) || pages < 1 || seenDirs.has(cleanDir)) return
    seenDirs.add(cleanDir)
    candidates.push({ pages, dir: cleanDir })
  }

  // A. Direct extract_pdf.py summary line(s): "PDF: <name> | pages=<N> | ... | dir=<out_dir>"
  const pdfSummaryRe = /^PDF:\s+.+\|\s*pages=(\d+)\s*\|.*\|\s*dir=([^\s|\r\n]+)/gm
  let m: RegExpExecArray | null
  while ((m = pdfSummaryRe.exec(outputText)) !== null) {
    if (m[1] && m[2]) {
      addCandidate(Number.parseInt(m[1], 10), m[2])
    }
  }

  // B. Universal structured JSON wrapper outputs containing "pdf_extract": { "pages": N, "dir": "..." }
  //    (e.g., bulk parsers or pipelines that invoke extract_pdf.py internally and emit JSON).
  if (outputText.includes('"pdf_extract"')) {
    let parsedOk = false
    try {
      const parsed = JSON.parse(outputText) as unknown
      const walk = (node: unknown) => {
        if (!node || typeof node !== "object") return
        if (Array.isArray(node)) {
          for (const item of node) walk(item)
          return
        }
        const obj = node as Record<string, unknown>
        const pe = obj.pdf_extract
        if (pe && typeof pe === "object" && !Array.isArray(pe)) {
          const rec = pe as Record<string, unknown>
          if (typeof rec.pages === "number" && typeof rec.dir === "string") {
            addCandidate(rec.pages, rec.dir)
          }
        }
        for (const val of Object.values(obj)) walk(val)
      }
      walk(parsed)
      parsedOk = true
    } catch {
      parsedOk = false
    }
    if (!parsedOk) {
      const jsonBlockRe = /"pdf_extract"\s*:\s*\{[^{}]*\}/g
      let jm: RegExpExecArray | null
      while ((jm = jsonBlockRe.exec(outputText)) !== null) {
        const block = jm[0]
        const pm = /"pages"\s*:\s*(\d+)/.exec(block)
        const dm = /"dir"\s*:\s*"([^"]+)"/.exec(block)
        if (pm?.[1] && dm?.[1]) {
          addCandidate(Number.parseInt(pm[1], 10), dm[1])
        }
      }
    }
  }

  return candidates
}

function extractVisualCheckPaths(
  outputText: string,
  dirs: SessionDirs,
  locationDir: string,
): { paths: string[]; claudeStyle: boolean } {
  // 0. Universal Claude-style PDF visual+text auto-attach:
  //    Whenever extract_pdf.py (directly or via any structured JSON wrapper) extracts PDF(s)
  //    whose combined rendered pages are <= MAX_CLAUDE_PDF_PAGES (15), attach ALL rendered page
  //    images in exact page order alongside the extracted text.
  //    Large PDFs (> 15 pages) skip full attach and fall through to selective exception mode.
  const pdfCandidates = collectClaudePdfCandidates(outputText)
  if (pdfCandidates.length > 0) {
    const declaredTotalPages = pdfCandidates.reduce((acc, c) => acc + c.pages, 0)
    if (declaredTotalPages >= 1 && declaredTotalPages <= MAX_CLAUDE_PDF_PAGES) {
      const allRenderedPaths: string[] = []
      const seen = new Set<string>()
      let totalBytes = 0
      let exceededCap = false

      for (const cand of pdfCandidates) {
        const metaHostPath = resolveSandboxHostPath(
          path.join(cand.dir, "metadata.json"),
          dirs,
          locationDir,
        )
        if (!metaHostPath) continue
        try {
          const meta = JSON.parse(readFileSync(metaHostPath, "utf8")) as {
            num_pages?: number
            rendered_pages?: Array<{ page?: number; path?: string }>
          }
          const rendered = Array.isArray(meta.rendered_pages)
            ? [...meta.rendered_pages].sort((a, b) => (a.page ?? 0) - (b.page ?? 0))
            : []
          if (allRenderedPaths.length + rendered.length > MAX_CLAUDE_PDF_PAGES) {
            exceededCap = true
            break
          }
          for (const entry of rendered) {
            if (!entry?.path || allRenderedPaths.length >= MAX_CLAUDE_PDF_PAGES) break
            const hostPath = resolveSandboxHostPath(entry.path, dirs, locationDir)
            if (!hostPath || seen.has(hostPath) || !imageMimeFromPath(hostPath)) continue
            try {
              const sz = statSync(hostPath).size
              if (sz <= 0 || sz > MAX_AUTO_ATTACH_BYTES) continue
              if (totalBytes + sz > MAX_CLAUDE_TOTAL_BYTES) break
              totalBytes += sz
              seen.add(hostPath)
              allRenderedPaths.push(hostPath)
            } catch {
              // Skip unreadable page image.
            }
          }
        } catch {
          // Skip unreadable metadata and continue cleanly.
        }
      }

      if (!exceededCap && allRenderedPaths.length > 0) {
        return { paths: allRenderedPaths, claudeStyle: true }
      }
    }
  }

  const rawPaths: string[] = []

  // 1. Explicit ledger/exception visual check lines:
  //    "Visual Check   : Open /path/pages/page_01.jpg, /path/pages/page_03.jpg ONLY if needed..."
  const visualCheckRe = /Visual Check\s*:\s*Open\s+(.+?)(?:\s+ONLY\b|\r?\n|$)/g
  let m: RegExpExecArray | null
  while ((m = visualCheckRe.exec(outputText)) !== null) {
    const chunk = m[1] || ""
    for (const part of chunk.split(",")) {
      const cleaned = part.trim()
      if (cleaned && imageMimeFromPath(cleaned)) {
        rawPaths.push(cleaned)
      }
    }
  }

  // 2. Explicit render_pages.py output lines:
  //    "  p.01: /path/pages/page_01.jpg (1413x2000, 180 KB)"
  if (/Rendered \d+ image\(s\) from /i.test(outputText)) {
    const renderLineRe = /^\s*p\.\d+\s*:\s*(\S+\.(?:jpg|jpeg|png|webp))\s*\(/gim
    while ((m = renderLineRe.exec(outputText)) !== null) {
      if (m[1]) rawPaths.push(m[1])
    }
  }

  // 3. Explicit low-OCR-confidence warning from extract_pdf.py:
  //    "PDF: ... | dir=<out_dir>" + "WARNING: Low OCR confidence (<0.70) on pages [1, 3]"
  const dirMatch = /\| dir=([^\s|\r\n]+)/.exec(outputText)
  const lowConfMatch = /WARNING:\s*Low OCR confidence[^[]*\[([^\]]+)\]/i.exec(outputText)
  if (dirMatch?.[1] && lowConfMatch?.[1]) {
    const outDir = dirMatch[1].trim()
    const pages = lowConfMatch[1]
      .split(",")
      .map((s) => Number.parseInt(s.trim(), 10))
      .filter((n) => Number.isFinite(n) && n > 0)
    for (const pno of pages.slice(0, MAX_AUTO_ATTACH_IMAGES)) {
      const padded = String(pno).padStart(2, "0")
      rawPaths.push(path.join(outDir, "pages", `page_${padded}.jpg`))
    }
  }

  const resolvedUnique: string[] = []
  const seen = new Set<string>()
  for (const raw of rawPaths) {
    if (resolvedUnique.length >= MAX_AUTO_ATTACH_IMAGES) break
    const hostPath = resolveSandboxHostPath(raw, dirs, locationDir)
    if (!hostPath || seen.has(hostPath)) continue
    const mime = imageMimeFromPath(hostPath)
    if (!mime) continue
    try {
      const sz = statSync(hostPath).size
      if (sz <= 0 || sz > MAX_AUTO_ATTACH_BYTES) continue
    } catch {
      continue
    }
    seen.add(hostPath)
    resolvedUnique.push(hostPath)
  }
  return { paths: resolvedUnique, claudeStyle: false }
}

function getShellResultText(result: Record<string, unknown>): string {
  const parts: string[] = []
  const content = result.content
  if (typeof content === "string") {
    parts.push(content)
  } else if (Array.isArray(content)) {
    for (const item of content) {
      if (item && typeof item === "object" && (item as { type?: unknown }).type === "text") {
        const t = (item as { text?: unknown }).text
        if (typeof t === "string") parts.push(t)
      }
    }
  }
  if (parts.length === 0 && result.output !== undefined) {
    if (typeof result.output === "string") {
      parts.push(result.output)
    } else if (typeof result.output === "object" && result.output !== null) {
      const outObj = result.output as Record<string, unknown>
      if (typeof outObj.output === "string") parts.push(outObj.output)
      else if (typeof outObj.stdout === "string") parts.push(outObj.stdout)
      else parts.push(JSON.stringify(result.output))
    }
  }
  return parts.join("\n")
}

const SESSION_ROOT = path.resolve(
  process.env.OPENCODE_SESSION_ROOT || "/tmp/opencode-sessions",
)
const BWRAP_MODE = (process.env.OPENCODE_SESSION_BWRAP || "auto").toLowerCase()
// Per-user config directory (where sandbox/install.sh and sandbox/init-postgres.sh write).
const USER_CONFIG_DIR = path.resolve(
  process.env.XDG_CONFIG_HOME
    ? path.join(process.env.XDG_CONFIG_HOME, "opencode")
    : path.join(homedir(), ".config", "opencode"),
)
// OPENCODE_CONFIG_DIR is set by the desktop app when it ships a bundled harness.
const CONFIG_DIR = path.resolve(process.env.OPENCODE_CONFIG_DIR || USER_CONFIG_DIR)
const DATA_DIR = path.resolve(
  process.env.XDG_DATA_HOME
    ? path.join(process.env.XDG_DATA_HOME, "opencode")
    : path.join(homedir(), ".local", "share", "opencode"),
)
const SKILLS_DIR = path.join(CONFIG_DIR, "skills")
const BLOBS_DIR = path.join(DATA_DIR, "blobs")

const ETC_RO_PATHS = [
  "/etc/resolv.conf",
  "/etc/hosts",
  "/etc/nsswitch.conf",
  "/etc/passwd",
  "/etc/group",
  "/etc/localtime",
  "/etc/timezone",
  "/etc/ld.so.cache",
  "/etc/ld.so.conf",
  "/etc/ld.so.conf.d",
  "/etc/ssl",
  "/etc/ca-certificates",
  "/etc/ca-certificates.conf",
  "/etc/fonts",
  "/etc/alternatives",
  "/etc/libreoffice",
]

function sanitizeSessionID(raw: string): string {
  const cleaned = raw.replace(/[^a-zA-Z0-9_-]/g, "_")
  if (!cleaned) {
    throw new Error("session-sandbox: invalid empty sessionID")
  }
  return cleaned
}

function shellQuote(arg: string): string {
  return `'${arg.replace(/'/g, "'\\''")}'`
}

function isInsideDir(targetPath: string, parentDir: string): boolean {
  const rel = path.relative(path.resolve(parentDir), path.resolve(targetPath))
  return rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel))
}

function safeRemoveDir(dir: string): void {
  // Linux overlayfs creates `ovlwork/work` with mode 0000; restore 0700 before removing.
  for (const sub of [path.join(dir, "ovlwork", "work"), path.join(dir, "ovlwork")]) {
    try {
      if (existsSync(sub)) chmodSync(sub, 0o700)
    } catch {
      // Ignore permission adjustment errors on non-overlay dirs.
    }
  }
  try {
    rmSync(dir, { recursive: true, force: true })
  } catch {
    // Never crash plugin lifecycle on cleanup.
  }
}

interface SessionDirs {
  id: string
  root: string
  work: string
  ovlwork: string
  tmp: string
  home: string
}

function ensureSessionDirs(sessionID: string): SessionDirs {
  const id = sanitizeSessionID(sessionID)
  const root = path.join(SESSION_ROOT, id)
  const work = path.join(root, "work")
  const ovlwork = path.join(root, "ovlwork")
  const tmp = path.join(root, "tmp")
  const home = path.join(root, "home")

  mkdirSync(SESSION_ROOT, { recursive: true, mode: 0o700 })
  mkdirSync(work, { recursive: true, mode: 0o700 })
  mkdirSync(ovlwork, { recursive: true, mode: 0o700 })
  mkdirSync(tmp, { recursive: true, mode: 0o700 })
  mkdirSync(home, { recursive: true, mode: 0o700 })

  return { id, root, work, ovlwork, tmp, home }
}

// The desktop assigns upload IDs before the server allocates a message ID.
// Stage only user attachment metadata. Never resolve paths from model/tool text.
const stageUploads = String.raw`
import os, re, sqlite3, shutil, stat, sys, pathlib
sid, private = sys.argv[1:]
db = pathlib.Path(os.getenv("XDG_DATA_HOME") or pathlib.Path.home()/".local/share")/"opencode/opencode.db"
if not db.exists(): sys.exit(0)
con = sqlite3.connect(db.as_uri()+"?mode=ro", uri=True, timeout=1)
rows = con.execute("""
  SELECT json_extract(a.value,'$.path'), json_extract(a.value,'$.name')
  FROM session_message m, json_each(m.data,'$.metadata.attachments') a
  WHERE m.session_id=? AND m.type='user' AND a.type='object'
""", (sid,))
flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
def descend(root, parts, create=False):
    fd = os.open(root, flags)
    try:
        for part in parts:
            if create:
                try: os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError: pass
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except:
        os.close(fd)
        raise
for src, name in rows:
    if not isinstance(src,str) or not isinstance(name,str): continue
    match = re.fullmatch(r"/tmp/opencode/uploads/(msg_[A-Za-z0-9]+)/([^/]+)",src)
    if not match or match[2]!=name or name in (".","..") or chr(0) in name: continue
    parts = ("opencode","uploads",match[1])
    srcdir = dst = None
    try:
        dst = descend(private, parts, True)
        try:
            os.stat(name,dir_fd=dst,follow_symlinks=False)
            continue
        except FileNotFoundError: pass
        srcdir = descend("/tmp", parts)
        with os.fdopen(os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=srcdir),"rb") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or st.st_nlink!=1: continue
            tmp = ".stage-"+os.urandom(12).hex()
            with os.fdopen(os.open(tmp,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600,dir_fd=dst),"wb") as out:
                try:
                    shutil.copyfileobj(f,out)
                    out.flush()
                    os.link(tmp,name,src_dir_fd=dst,dst_dir_fd=dst,follow_symlinks=False)
                finally: os.unlink(tmp,dir_fd=dst)
    except FileExistsError: pass
    except OSError as e: print("upload staging errno",e.errno,file=sys.stderr)
    finally:
        if dst is not None: os.close(dst)
        if srcdir is not None: os.close(srcdir)
`

const stagedUploadsSig = new Map<string, string>()

function uploadsDirectorySignature(): string | null {
  const root = "/tmp/opencode/uploads"
  if (!existsSync(root)) return null
  try {
    const entries = readdirSync(root).sort()
    const parts: string[] = [String(statSync(root).mtimeMs)]
    for (const entry of entries) {
      try {
        const st = statSync(path.join(root, entry))
        parts.push(`${entry}:${st.mtimeMs}:${st.size}`)
      } catch {
        // Ignore transient entries being written/removed concurrently.
      }
    }
    return parts.join("|")
  } catch {
    return null
  }
}

function stageSessionUploads(dirs: SessionDirs) {
  if (process.platform !== "linux") return
  const sig = uploadsDirectorySignature()
  if (!sig) return
  if (stagedUploadsSig.get(dirs.id) === sig) return
  const result = spawnSync("/usr/bin/python3", ["-I", "-c", stageUploads, dirs.id, dirs.tmp], { timeout: 15000 })
  if (result.status !== 0 || result.stderr?.length) {
    console.warn("session-sandbox: attachment staging failed")
  } else {
    stagedUploadsSig.set(dirs.id, sig)
  }
}

function probeBwrap(): boolean {
  if (BWRAP_MODE === "0" || BWRAP_MODE === "false" || BWRAP_MODE === "off") {
    return false
  }
  if (process.platform !== "linux") {
    return false
  }
  const res = spawnSync(
    "bwrap",
    [
      "--new-session",
      "--unshare-pid",
      "--die-with-parent",
      "--ro-bind",
      "/usr",
      "/usr",
      "--ro-bind",
      "/bin",
      "/bin",
      "--ro-bind",
      "/lib",
      "/lib",
      ...(existsSync("/lib64") ? ["--ro-bind", "/lib64", "/lib64"] : []),
      "--proc",
      "/proc",
      "--dev",
      "/dev",
      "/bin/true",
    ],
    { stdio: "ignore", timeout: 3000 },
  )
  return res.status === 0
}

function probeBwrapOverlay(projectDir: string): boolean {
  if (!existsSync(projectDir) || projectDir === "/") return false
  const probeRoot = path.join(SESSION_ROOT, `.ovl_probe_${process.pid}_${Date.now()}`)
  const upper = path.join(probeRoot, "upper")
  const ovlwork = path.join(probeRoot, "ovlwork")
  try {
    mkdirSync(upper, { recursive: true, mode: 0o700 })
    mkdirSync(ovlwork, { recursive: true, mode: 0o700 })
    const res = spawnSync(
      "bwrap",
      [
        "--new-session",
        "--unshare-pid",
        "--die-with-parent",
        "--ro-bind",
        "/usr",
        "/usr",
        "--ro-bind",
        "/bin",
        "/bin",
        "--ro-bind",
        "/lib",
        "/lib",
        ...(existsSync("/lib64") ? ["--ro-bind", "/lib64", "/lib64"] : []),
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--overlay-src",
        projectDir,
        "--overlay",
        upper,
        ovlwork,
        "/mnt",
        "/bin/true",
      ],
      { stdio: "ignore", timeout: 3000 },
    )
    return res.status === 0
  } catch {
    return false
  } finally {
    safeRemoveDir(probeRoot)
  }
}

function assertNotForeignSession(targetPath: string, currentSessionID: string): void {
  const resolved = path.resolve(targetPath)
  const rel = path.relative(SESSION_ROOT, resolved)
  if (!rel || rel.startsWith("..") || path.isAbsolute(rel)) {
    return
  }
  const owner = rel.split(path.sep)[0]
  const current = sanitizeSessionID(currentSessionID)
  if (owner && owner !== current) {
    throw new Error(
      `Cross-session access blocked: session "${current}" cannot access files belonging to another session.`,
    )
  }
}

function assertCommandNotForeignSession(command: string, currentSessionID: string): void {
  const current = sanitizeSessionID(currentSessionID)
  const escapedRoot = SESSION_ROOT.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
  const regex = new RegExp(`${escapedRoot}/([a-zA-Z0-9_-]+)`, "g")
  let match: RegExpExecArray | null
  while ((match = regex.exec(command)) !== null) {
    if (match[1] && match[1] !== current) {
      throw new Error(
        `Cross-session command blocked: session "${current}" cannot reference another session's sandbox.`,
      )
    }
  }
}

function wrapCommandInBwrap(
  command: string,
  dirs: SessionDirs,
  projectDir: string,
  requestedCwd: string,
  useOverlay: boolean,
): string {
  const args: string[] = [
    "bwrap",
    "--new-session",
    "--unshare-pid",
    "--die-with-parent",
    "--ro-bind",
    "/usr",
    "/usr",
    "--ro-bind",
    "/bin",
    "/bin",
    "--ro-bind",
    "/lib",
    "/lib",
  ]

  if (existsSync("/lib64")) {
    args.push("--ro-bind", "/lib64", "/lib64")
  }

  for (const etcPath of ETC_RO_PATHS) {
    if (existsSync(etcPath)) {
      args.push("--ro-bind", etcPath, etcPath)
    }
  }

  args.push("--proc", "/proc", "--dev", "/dev")

  // Private /tmp per session (completely hides other sessions' /tmp and /tmp/opencode-sessions)
  args.push("--bind", dirs.tmp, "/tmp")

  // Private writable session workspace
  args.push("--dir", "/workspace")
  args.push("--bind", dirs.work, "/workspace/work")
  args.push("--bind", dirs.work, dirs.work)
  args.push("--bind", dirs.home, dirs.home)

  // Mount the active project/evidence directory (never exposing SESSION_ROOT)
  const resolvedProject = path.resolve(projectDir)
  const hasProject =
    existsSync(resolvedProject) &&
    !isInsideDir(resolvedProject, SESSION_ROOT) &&
    resolvedProject !== "/"

  if (hasProject) {
    args.push("--ro-bind", resolvedProject, "/workspace/input")
    if (resolvedProject !== "/workspace/work" && resolvedProject !== "/workspace/input") {
      if (useOverlay) {
        // Copy-on-write overlay: project files are immediately readable at their real path,
        // while all writes go strictly into this session's private `dirs.work` upper layer.
        args.push("--overlay-src", resolvedProject)
        args.push("--overlay", dirs.work, dirs.ovlwork, resolvedProject)
      } else {
        args.push("--ro-bind", resolvedProject, resolvedProject)
      }
    }
  }

  // Read-only access to OpenCode skills, uploaded media blobs, and user local Python packages/models
  if (existsSync(SKILLS_DIR)) {
    args.push("--ro-bind", SKILLS_DIR, SKILLS_DIR)
  }
  if (existsSync(BLOBS_DIR)) {
    args.push("--ro-bind", BLOBS_DIR, BLOBS_DIR)
  }
  const localLib = path.join(homedir(), ".local", "lib")
  if (existsSync(localLib)) {
    args.push("--ro-bind", localLib, localLib)
  }
  for (const venvDir of [process.env.VIRTUAL_ENV, "/opt/arcnave/venv"]) {
    if (venvDir && existsSync(venvDir)) {
      args.push("--ro-bind", venvDir, venvDir)
    }
  }

  // Cyber-Arc PostgreSQL local Unix socket + env file (read-only) + dedicated output root
  const pgSocketDir = process.env.CYBERARC_PG_SOCKET_DIR || "/var/run/postgresql"
  if (pgSocketDir && existsSync(pgSocketDir)) {
    args.push("--bind", pgSocketDir, pgSocketDir)
  }
  // init-postgres.sh writes the env file to ~/.config/opencode; look there too when
  // OPENCODE_CONFIG_DIR points at a bundled harness.
  const pgEnvCandidates = process.env.CYBERARC_ENV_FILE
    ? [process.env.CYBERARC_ENV_FILE]
    : [path.join(CONFIG_DIR, "cyberarc-pg.env"), path.join(USER_CONFIG_DIR, "cyberarc-pg.env")]
  const pgEnvFile = pgEnvCandidates.find((candidate) => existsSync(candidate)) ?? pgEnvCandidates[0]
  if (existsSync(pgEnvFile)) {
    args.push("--ro-bind", pgEnvFile, pgEnvFile)
  }
  const outputRoot = process.env.CYBERARC_OUTPUT_ROOT || path.join(homedir(), ".local", "share", "cyberarc", "outputs")
  if (existsSync(outputRoot)) {
    args.push("--bind", outputRoot, outputRoot)
  }

  // Default CWD: with overlay, start right in resolvedProject so `ls`, relative paths,
  // and writes all work seamlessly while staying 100% isolated inside `dirs.work`.
  let chdirTarget = dirs.work
  if (useOverlay && hasProject) {
    if (isInsideDir(requestedCwd, resolvedProject)) {
      chdirTarget = requestedCwd
    } else if (isInsideDir(requestedCwd, dirs.work)) {
      chdirTarget = requestedCwd
    } else {
      chdirTarget = resolvedProject
    }
  } else if (isInsideDir(requestedCwd, dirs.work)) {
    chdirTarget = requestedCwd
  }

  const cyberEnvArgs: string[] = []
  for (const k of [
    "CYBERARC_DATABASE_URL",
    "CYBERARC_PG_SOCKET_DIR",
    "CYBERARC_ENV_FILE",
    "CYBERARC_CASE_ID",
    "CYBERARC_USER",
    "CYBERARC_ROLE",
    "CYBERARC_MODEL_VERSION",
    "CYBERARC_MODEL_SHA256",
    "CYBERARC_OUTPUT_ROOT",
    "CYBERARC_PADDLEOCRVL_SERVICE_URL",
    "CYBERARC_DISABLE_PADDLEOCRVL",
    "CYBERARC_VLM_FALLBACK_URL",
    "CYBERARC_VLM_FALLBACK_KEY",
    "CYBERARC_VLM_FALLBACK_MODEL",
  ]) {
    if (process.env[k]) {
      cyberEnvArgs.push("--setenv", k, process.env[k]!)
    }
  }

  args.push(
    "--chdir",
    chdirTarget,
    "--setenv",
    "TMPDIR",
    "/tmp",
    "--setenv",
    "TEMP",
    "/tmp",
    "--setenv",
    "TMP",
    "/tmp",
    "--setenv",
    "SESSION_WORK_DIR",
    dirs.work,
    "--setenv",
    "SESSION_INPUT_DIR",
    "/workspace/input",
    "--setenv",
    "OMP_NUM_THREADS",
    process.env.OMP_NUM_THREADS || "4",
    "--setenv",
    "OPENBLAS_NUM_THREADS",
    process.env.OPENBLAS_NUM_THREADS || "4",
    ...cyberEnvArgs,
    "/bin/bash",
    "-lc",
    command,
  )

  return args.map(shellQuote).join(" ")
}

export default Plugin.define({
  id: "session-sandbox",
  async setup(ctx) {
    const bwrapAvailable = probeBwrap()
    const locationDir = path.resolve(ctx.location?.directory || process.cwd())
    const bwrapOverlayAvailable = bwrapAvailable && probeBwrapOverlay(locationDir)

    // Remove cross-session tools completely from the active tool catalog (hardens v2.6+ default)
    const toolTransformReg = await ctx.tool.transform((editor) => {
      for (const tool of editor.list()) {
        if (tool.id.startsWith("opencode_session_")) {
          editor.remove(tool.id)
        }
      }
    })

    // ArcSand backend for hosts where Bubblewrap is not available (see header, item 6).
    const arcsand = arcsandSettings(ARCSAND_DEFAULT_TEMPLATE)
    const shellHooks = (ctx as { shell?: { hook?: unknown } }).shell
    const shellHookAvailable = typeof shellHooks?.hook === "function"
    let arcsandProbe: { at: number; healthy: boolean } | undefined
    let warnedHostFallback = false
    const arcsandReachable = async (): Promise<boolean> => {
      if (!arcsandProbe || Date.now() - arcsandProbe.at > 15_000) {
        arcsandProbe = { at: Date.now(), healthy: await arcsandHealthy(arcsand.url) }
      }
      return arcsandProbe.healthy
    }
    const warnHostFallback = (reason: string) => {
      if (warnedHostFallback) return
      warnedHostFallback = true
      console.warn(`[session-sandbox] ${reason}; shell commands run on the host without a sandbox.`)
    }
    /** "arcsand": run in ArcSand. "host": legacy unsandboxed fallback. Throws to block the command. */
    const fallbackBackend = async (): Promise<"arcsand" | "host"> => {
      if (arcsand.explicit) {
        if (arcsand.allowHostFallback && !(await arcsandReachable())) {
          warnHostFallback(`ArcSand at ${arcsand.url} is not reachable and ARCSAND_ALLOW_HOST_FALLBACK=1`)
          return "host"
        }
        return "arcsand"
      }
      if (process.platform !== "linux" && (await arcsandReachable())) return "arcsand"
      if (arcsand.required) {
        throw new Error(
          `Sandbox unavailable: ARCSAND_REQUIRED=1 but ArcSand is not reachable at ${arcsand.url}. The command was not run.`,
        )
      }
      if (process.platform !== "linux") warnHostFallback(`ArcSand is not running at ${arcsand.url}`)
      return "host"
    }
    const arcsandForwardEnv = (): Record<string, string> => {
      const out: Record<string, string> = {}
      for (const key of ARCSAND_FORWARD_ENV) {
        const value = process.env[key]
        if (value) out[key] = value
      }
      return out
    }

    // Turns the marker left by the tool hook into the client call for the shell actually used.
    const shellReg = shellHookAvailable
      ? await (
          shellHooks as {
            hook: (
              name: "create.before",
              cb: (input: { command: string; shell: string; env: Record<string, string | undefined> }) => void,
            ) => Promise<{ dispose: () => Promise<void> }>
          }
        ).hook("create.before", (invocation) => {
          const requestFile = takeMarkedRequest(invocation.command)
          if (!requestFile) return
          const line = clientCommandLine(invocation.shell, process.execPath, ARCSAND_CLIENT, requestFile)
          if (!line) {
            rmSync(requestFile, { force: true })
            throw new Error(
              `Sandbox unavailable: the ArcSand client path cannot be quoted safely for ${invocation.shell}. The command was not run.`,
            )
          }
          invocation.command = line
          // The bundled OpenCode executable doubles as the JavaScript runtime for the client.
          invocation.env.BUN_BE_BUN = "1"
        })
      : undefined

    const toolReg = await ctx.tool.hook("execute.before", async (event) => {
      if (!event.sessionID) return
      const dirs = ensureSessionDirs(String(event.sessionID))
      stageSessionUploads(dirs)
      const toolName = event.tool
      const rawInput = event.input
      if (!rawInput || typeof rawInput !== "object") return
      const input = rawInput as Record<string, unknown>

      // 1. Isolate shell commands per session
      if (toolName === "shell" || toolName === "bash") {
        const cmd = typeof input.command === "string" ? input.command : ""
        assertCommandNotForeignSession(cmd, dirs.id)

        let activeProjectDir = locationDir
        let targetCwd = bwrapOverlayAvailable ? locationDir : dirs.work

        if (typeof input.workdir === "string" && input.workdir.trim().length > 0) {
          const resolvedWorkdir = path.isAbsolute(input.workdir)
            ? path.resolve(input.workdir)
            : path.resolve(targetCwd, input.workdir)
          assertNotForeignSession(resolvedWorkdir, dirs.id)
          if (isInsideDir(resolvedWorkdir, dirs.work)) {
            targetCwd = resolvedWorkdir
          } else if (isInsideDir(resolvedWorkdir, locationDir)) {
            targetCwd = bwrapOverlayAvailable ? resolvedWorkdir : dirs.work
          } else if (
            existsSync(resolvedWorkdir) &&
            !isInsideDir(resolvedWorkdir, SESSION_ROOT) &&
            resolvedWorkdir !== "/"
          ) {
            activeProjectDir = resolvedWorkdir
            targetCwd = bwrapOverlayAvailable ? resolvedWorkdir : dirs.work
          }
        }

        if (bwrapAvailable) {
          const canOverlayActive =
            activeProjectDir === locationDir
              ? bwrapOverlayAvailable
              : bwrapOverlayAvailable && probeBwrapOverlay(activeProjectDir)
          input.workdir = dirs.work
          input.command = wrapCommandInBwrap(
            cmd,
            dirs,
            activeProjectDir,
            targetCwd,
            canOverlayActive,
          )
        } else if ((await fallbackBackend()) === "arcsand") {
          // No Bubblewrap on this host: run the command inside the session's ArcSand sandbox.
          // `input.command` only carries a marker; the command itself travels in a request file
          // and is never placed on a host command line.
          if (!shellHookAvailable) {
            throw new Error(
              "Sandbox unavailable: this OpenCode version has no shell hook for the ArcSand backend. The command was not run.",
            )
          }
          const hostCwd = isInsideDir(targetCwd, dirs.work) ? targetCwd : dirs.work
          const requestFile = writeArcSandRequest({
            settings: arcsand,
            sessionId: dirs.id,
            sessionDir: dirs.root,
            workDir: dirs.work,
            tmpDir: dirs.tmp,
            projectDir: activeProjectDir,
            skillsDir: SKILLS_DIR,
            command: cmd,
            hostCwd,
            extraEnv: arcsandForwardEnv(),
          })
          input.workdir = dirs.work
          input.command = arcsandMarker(requestFile)
        } else {
          // Fallback inside nested containers/macOS: strict per-session workdir + TMPDIR
          input.workdir = isInsideDir(targetCwd, dirs.work) ? targetCwd : dirs.work
          const envPrefix = [
            `export TMPDIR=${shellQuote(dirs.tmp)}`,
            `export TEMP=${shellQuote(dirs.tmp)}`,
            `export TMP=${shellQuote(dirs.tmp)}`,
            `export SESSION_WORK_DIR=${shellQuote(dirs.work)}`,
            `export SESSION_INPUT_DIR=${shellQuote(activeProjectDir)}`,
          ].join(" && ")
          input.command = `${envPrefix} && ${cmd}`
        }
        return
      }

      // 2. Isolate file tools per session
      if (
        toolName === "read" ||
        toolName === "write" ||
        toolName === "edit" ||
        toolName === "glob" ||
        toolName === "grep"
      ) {
        if (typeof input.path === "string" && input.path.trim().length > 0) {
          const p = input.path.trim()
          // Sandbox paths printed by ArcSand commands (/workspace/work/..., /tmp/...) refer to
          // files mirrored into this session's private directories on the host.
          if (!bwrapAvailable && (arcsand.explicit || process.platform !== "linux")) {
            const mirrored = guestPathToHost(
              p,
              sessionMappings({ workDir: dirs.work, tmpDir: dirs.tmp, projectDir: locationDir, skillsDir: SKILLS_DIR }),
            )
            const readOnlyTool = toolName === "read" || toolName === "grep" || toolName === "glob"
            if (mirrored && (readOnlyTool || isInsideDir(mirrored, dirs.root)) && !existsSync(path.resolve(p))) {
              assertNotForeignSession(mirrored, dirs.id)
              input.path = mirrored
              return
            }
          }
          if (path.isAbsolute(p)) {
            const resolved = path.resolve(p)
            assertNotForeignSession(resolved, dirs.id)

            // Route host /tmp/* file operations into this session's private tmp/
            // (skipping paths that belong to SESSION_ROOT or the active project directory)
            if (
              (resolved === "/tmp" || resolved.startsWith("/tmp/")) &&
              !isInsideDir(resolved, SESSION_ROOT) &&
              !isInsideDir(resolved, locationDir)
            ) {
              const relTmp = path.relative("/tmp", resolved)
              input.path = path.resolve(dirs.tmp, relTmp)
              return
            }

            // Route writes/edits inside the project directory into this session's private work/
            // (matching the bwrap overlay upper layer so evidence & other sessions stay untouched)
            if (
              (toolName === "write" || toolName === "edit") &&
              isInsideDir(resolved, locationDir) &&
              !isInsideDir(resolved, dirs.work)
            ) {
              const relProj = path.relative(locationDir, resolved)
              input.path = path.resolve(dirs.work, relProj)
              return
            }

            // On read/grep/glob targeting a subpath inside the project directory,
            // prefer this session's private overlay write if present (leave bare project root as-is)
            if (
              (toolName === "read" || toolName === "grep" || toolName === "glob") &&
              isInsideDir(resolved, locationDir) &&
              !isInsideDir(resolved, dirs.work)
            ) {
              const relProj = path.relative(locationDir, resolved)
              if (relProj && relProj !== ".") {
                const overlayCandidate = path.resolve(dirs.work, relProj)
                if (existsSync(overlayCandidate)) {
                  input.path = overlayCandidate
                }
              }
            }
          } else if (toolName === "write" || toolName === "edit") {
            const candidate = path.resolve(dirs.work, p)
            assertNotForeignSession(candidate, dirs.id)
            input.path = candidate
          } else if (toolName === "read" || toolName === "grep" || toolName === "glob") {
            if (p !== "." && p !== "./") {
              const sessionCandidate = path.resolve(dirs.work, p)
              if (existsSync(sessionCandidate)) {
                input.path = sessionCandidate
              }
            }
          }
        }
      }
    })

    // 2b. Official OpenCode V2 `execute.after` hook:
    //     (a) Deterministic truncation / oversized-output verification guard (universal).
    //     (b) Auto-attach exception visual cross-check images via Tool.FileContent
    //         (image BEFORE text per Vision best practices).
    const TRUNCATION_RE =
      /(?:output\s+truncated|\btruncated\b.*(?:chars|bytes|lines|output)|lines?\s+omitted|full\s+output\s+saved\s+to|showing\s+first\s+\d+\s+(?:of|lines|rows)|\.\.\.\s*\(\d+\s+more\))/i
    const OVERSIZED_OUTPUT_CHARS = 24_000
    const VERIFICATION_GUARD_NOTE =
      "\n[Verification guard: Tool output is truncated or oversized. Do not count rows, subtract totals mentally, or declare zero mismatches from partial output. Compute and print exact mutually exclusive bucket totals summing to 100% of items in Python (or use bundled deterministic scripts such as reconcile_docs.py / verify_ledger.py) before answering.]"

    const toolAfterReg = await ctx.tool.hook("execute.after", (event) => {
      if (event.status !== "completed" || !event.sessionID) return
      const isShell = event.tool === "shell" || event.tool === "bash" || event.tool === "execute"
      const isInspect = isShell || event.tool === "read" || event.tool === "grep" || event.tool === "glob"
      if (!isInspect) return
      const res = event.result as Record<string, unknown> | undefined
      if (!res || typeof res !== "object") return

      const outputText = getShellResultText(res)
      if (!outputText) return

      const meta =
        res.metadata && typeof res.metadata === "object"
          ? (res.metadata as Record<string, unknown>)
          : undefined
      const isTruncated =
        meta?.truncated === true ||
        meta?.truncation != null ||
        TRUNCATION_RE.test(outputText) ||
        outputText.length > OVERSIZED_OUTPUT_CHARS

      const hasFilePart =
        Array.isArray(res.content) &&
        res.content.some((p) => p && typeof p === "object" && (p as { type?: unknown }).type === "file")

      const imageParts: Array<{ type: "file"; uri: string; mime: string; name: string }> = []
      const attachedNames: string[] = []
      let claudeStyle = false

      if (isShell && !hasFilePart) {
        const dirs = ensureSessionDirs(String(event.sessionID))
        const extracted = extractVisualCheckPaths(outputText, dirs, locationDir)
        claudeStyle = extracted.claudeStyle
        for (const hostPath of extracted.paths) {
          const mime = imageMimeFromPath(hostPath)
          if (!mime) continue
          try {
            const bytes = readFileSync(hostPath)
            const name = path.basename(hostPath)
            imageParts.push({
              type: "file",
              uri: `data:${mime};base64,${bytes.toString("base64")}`,
              mime,
              name,
            })
            attachedNames.push(name)
          } catch {
            // Never fail a completed shell command if an image cannot be read.
          }
        }
      }

      if (imageParts.length === 0 && !isTruncated) return

      const existingParts: Array<Record<string, unknown>> = []
      if (typeof res.content === "string") {
        existingParts.push({ type: "text", text: res.content })
      } else if (Array.isArray(res.content) && res.content.length > 0) {
        for (const item of res.content) {
          if (item && typeof item === "object") {
            existingParts.push(item as Record<string, unknown>)
          }
        }
      } else {
        existingParts.push({ type: "text", text: outputText })
      }

      let suffix = ""
      if (imageParts.length > 0) {
        suffix += claudeStyle
          ? `\n[Claude-style visual+text auto-attach: ${attachedNames.length} page image(s) attached in exact order (${attachedNames.join(", ")}) BEFORE extracted text — image #1 = ${attachedNames[0]}, ..., image #${attachedNames.length} = ${attachedNames[attachedNames.length - 1]}. Inspect these images directly for visual details (stamps, seals, signatures, pen ticks, logos, layout, and spelling verification); keep reconciled numeric counts/sums from ledger_verified.json as final authority.]`
          : `\n[Auto-attached visual cross-check image(s): ${attachedNames.join(", ")} — use these images to read printed dates, party names, stamps, and garbled text; keep reconciled numeric counts/sums from ledger_verified.json as final authority.]`
      }
      if (isTruncated && !outputText.includes("[Verification guard:")) {
        suffix += VERIFICATION_GUARD_NOTE
      }

      if (suffix) {
        const lastTextIdx = existingParts.findLastIndex((p) => p.type === "text" && typeof p.text === "string")
        if (lastTextIdx >= 0) {
          existingParts[lastTextIdx] = {
            ...existingParts[lastTextIdx],
            text: String(existingParts[lastTextIdx].text) + suffix,
          }
        } else {
          existingParts.push({ type: "text", text: suffix.trim() })
        }
      }

      event.result = {
        ...res,
        content: imageParts.length > 0 ? [...imageParts, ...existingParts] : existingParts,
      }
    })

    // 3. Auto-cleanup private session directory when a session is deleted
    const abort = new AbortController()
    void (async () => {
      try {
        for await (const ev of ctx.event.subscribe({
          types: ["session.deleted"],
          signal: abort.signal,
        })) {
          const props = (ev as { properties?: { sessionID?: string; info?: { id?: string } } })
            .properties
          const deletedId = props?.sessionID || props?.info?.id
          if (typeof deletedId === "string" && deletedId.length > 0) {
            const safeId = sanitizeSessionID(deletedId)
            const target = path.join(SESSION_ROOT, safeId)
            // Remove host-side staged uploads belonging strictly to this deleted session
            const stagedUploadsDir = path.join(target, "tmp", "opencode", "uploads")
            if (existsSync(stagedUploadsDir)) {
              try {
                for (const entry of readdirSync(stagedUploadsDir)) {
                  if (/^msg_[A-Za-z0-9_-]+$/.test(entry)) {
                    safeRemoveDir(path.join("/tmp", "opencode", "uploads", entry))
                  }
                }
              } catch {
                // Best-effort cleanup of host upload folders.
              }
            }
            // Remove the session's ArcSand sandbox (if one was created) before its state is deleted.
            await deleteSessionSandbox(target)
            safeRemoveDir(target)
            stagedUploadsSig.delete(safeId)
          }
        }
      } catch {
        // Subscription ended on plugin disposal.
      }
    })()

    return async () => {
      abort.abort()
      await toolAfterReg.dispose()
      await toolReg.dispose()
      await shellReg?.dispose()
      await toolTransformReg.dispose()
    }
  },
})
