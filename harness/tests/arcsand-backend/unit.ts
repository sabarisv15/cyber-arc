// Pure unit checks for the ArcSand backend helpers (no server needed).
// Run with: BUN_BE_BUN=1 <opencode> harness/tests/arcsand-backend/unit.ts
import {
  arcsandSettings,
  clientCommandLine,
  guestPathToHost,
  hostPathToGuest,
  parseEnvFile,
  resolveToken,
  translateCommandPaths,
} from "../../plugins/session-sandbox/arcsand.ts"

let failed = 0
function check(name: string, actual: unknown, expected: unknown) {
  const ok = JSON.stringify(actual) === JSON.stringify(expected)
  console.log(`${ok ? "[PASS]" : "[FAIL]"} ${name}`)
  if (!ok) {
    failed++
    console.log(`       expected: ${JSON.stringify(expected)}\n       actual:   ${JSON.stringify(actual)}`)
  }
}

const maps = [
  { host: "/tmp/s/work", guest: "/workspace/work" },
  { host: "/tmp/s/tmp", guest: "/tmp" },
  { host: "/home/u/proj", guest: "/workspace/input" },
]
check(
  "host paths in a command are translated at path boundaries only",
  translateCommandPaths(`python3 /tmp/s/work/a.py --in "/home/u/proj/My Docs/x.pdf" > /tmp/s/tmp/o.txt; ls /home/u/project2 /tmp/s/workbench`, maps),
  `python3 /workspace/work/a.py --in "/workspace/input/My Docs/x.pdf" > /tmp/o.txt; ls /home/u/project2 /tmp/s/workbench`,
)
check("sandbox path maps to the mirrored host file", guestPathToHost("/workspace/work/a/b.txt", maps), "/tmp/s/work/a/b.txt")
check("sandbox path traversal is not mapped", guestPathToHost("/workspace/work/../../etc/passwd", maps), null)
check("relative path is not mapped", guestPathToHost("relative/x", maps), null)
check("host cwd maps into the sandbox", hostPathToGuest("/tmp/s/work/sub/dir", maps), "/workspace/work/sub/dir")
check("host path outside every root is not mapped", hostPathToGuest("/etc", maps), null)

check(
  "PowerShell: single quotes are doubled and the exit code is propagated",
  clientCommandLine("C:\\Program Files\\PowerShell\\7\\pwsh.exe", "C:\\Users\\O'Brien\\CLI.exe", "C:\\h\\arcsand.ts", "C:\\t\\r.json"),
  "& 'C:\\Users\\O''Brien\\CLI.exe' 'C:\\h\\arcsand.ts' 'C:\\t\\r.json'; exit $LASTEXITCODE",
)
check(
  "PowerShell: typographic quotes are doubled too",
  clientCommandLine("powershell.exe", "C:\\a\u2019b\\CLI.exe", "s", "r"),
  "& 'C:\\a\u2019\u2019b\\CLI.exe' 's' 'r'; exit $LASTEXITCODE",
)
check(
  "cmd.exe: paths are double-quoted behind call",
  clientCommandLine("C:\\Windows\\System32\\cmd.exe", "C:\\Users\\A B\\CLI.exe", "C:\\h\\arcsand.ts", "C:\\t\\r.json"),
  'call "C:\\Users\\A B\\CLI.exe" "C:\\h\\arcsand.ts" "C:\\t\\r.json"',
)
check("cmd.exe: paths with metacharacters are refused", clientCommandLine("cmd.exe", "C:\\50%off\\CLI.exe", "s", "r"), null)
check(
  "POSIX shells: single quotes are escaped",
  clientCommandLine("/bin/zsh", "/Applications/Arc Nave.app/CLI", "/x/it's/arcsand.ts", "/tmp/r.json"),
  "exec '/Applications/Arc Nave.app/CLI' '/x/it'\\''s/arcsand.ts' '/tmp/r.json'",
)

check("env file parsing handles CRLF, comments, quotes and '=' in values", parseEnvFile('# c\r\nA=1\r\nB="two words"\r\nT=abc=def\r\n'), {
  A: "1",
  B: "two words",
  T: "abc=def",
})
check("placeholder token is not accepted", resolveToken({ ARCSAND_API_TOKEN: "change-me-in-production" }), undefined)
check("token from the environment wins", resolveToken({ ARCSAND_API_TOKEN: "tok" }), "tok")

const explicit = arcsandSettings("arcsand-general:latest", { ARCSAND_URL: "http://10.0.0.5:8085/" })
check("ARCSAND_URL makes ArcSand explicit and strips the trailing slash", [explicit.url, explicit.explicit], ["http://10.0.0.5:8085", true])
const auto = arcsandSettings("arcsand-cyber:latest", { ARCSAND_TEMPLATE: " " })
check("defaults: local URL, not explicit, product template", [auto.url, auto.explicit, auto.template], ["http://127.0.0.1:8085", false, "arcsand-cyber:latest"])

console.log(failed === 0 ? "=== ArcSand backend unit checks passed ===" : `=== ${failed} unit check(s) FAILED ===`)
process.exit(failed === 0 ? 0 : 1)
