// Test helper: writes an ArcSand request for one command and prints the host command line the
// plugin would hand to the shell. Usage: make-request.ts <fixture dir> <command> [host cwd]
import path from "node:path"
import { fileURLToPath } from "node:url"
import { arcsandSettings, clientCommandLine, writeArcSandRequest } from "../../plugins/session-sandbox/arcsand.ts"

const [fixture, command, hostCwd] = process.argv.slice(2)
const client = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../plugins/session-sandbox/arcsand.ts")
const requestFile = writeArcSandRequest({
  settings: arcsandSettings(process.env.E2E_TEMPLATE || "arcsand-general:latest"),
  sessionId: "ses_fixture",
  sessionDir: path.join(fixture, "sess"),
  workDir: path.join(fixture, "sess", "work"),
  tmpDir: path.join(fixture, "sess", "tmp"),
  projectDir: path.join(fixture, "proj"),
  skillsDir: path.join(fixture, "skills"),
  command,
  hostCwd: hostCwd || path.join(fixture, "sess", "work"),
})
console.log(clientCommandLine(process.env.E2E_SHELL || "/bin/bash", process.execPath, client, requestFile))
