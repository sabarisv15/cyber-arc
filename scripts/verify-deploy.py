#!/usr/bin/env python3
"""Static release rules for the ArcNave / Cyber-Arc bundle (deploy, harness, CI, supply chain).

Called by scripts/verify-arcnave.sh and scripts/verify-cyber-arc.sh. This file is identical in
both repositories; everything product-specific lives in PRODUCTS below.

    python3 scripts/verify-deploy.py --product arcnave|cyber-arc [--root DIR]

Every rule prints one [PASS] or [FAIL] line. All rules always run, so one invocation reports
every problem; the exit code is 1 when any rule failed. Nothing here needs network access.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tomllib

PRODUCTS = {
    "arcnave": {
        "name": "ArcNave",
        "exe_stem": "ArcNave",
        "product_id": "in.arcnave.desktop",
        "app_id": "ArcNave.Desktop.Win64",
        "iss": "ArcNave.iss",
        "repo": "arcnave",
        "verify_script": "verify-arcnave.sh",
        "sandbox_template": "general",
        "plugin_template": "arcsand-general:latest",
        "skills": 14,
        "extra_files": [],
    },
    "cyber-arc": {
        "name": "Cyber-Arc",
        "exe_stem": "CyberArc",
        "product_id": "in.arcnave.cyber-arc",
        "app_id": "CyberArc.Desktop.Win64",
        "iss": "CyberArc.iss",
        "repo": "cyber-arc",
        "verify_script": "verify-cyber-arc.sh",
        "sandbox_template": "cyber",
        "plugin_template": "arcsand-cyber:latest",
        "skills": 19,
        "extra_files": [
            "harness/db/schema.sql",
            "harness/plugins/cybercrime-guardrails/index.ts",
            "harness/sandbox/init-postgres.sh",
        ],
    },
}

# Pinned third-party versions this repository is expected to carry.
ARCSAND_REF = "v1.0.0"
CLI_ASSETS = (
    "opencode-windows-x64-baseline.zip",
    "opencode-darwin-arm64.zip",
    "opencode-darwin-x64.zip",
    "opencode-linux-x64.tar.gz",
    "opencode-linux-arm64.tar.gz",
)
DEFAULT_PORT = "4096"
LAUNCHERS = ("Launch-ArcNave.bat", "Start-ArcNave-LAN.bat", "Start-ArcNave-GCloud.bat")

ROOT = pathlib.Path(".")
P: dict = {}
RESULTS: list[tuple[str, list[str]]] = []


def rule(title: str):
    """Register a rule: the function returns a list of problems (empty list = pass)."""

    def wrap(fn):
        try:
            problems = list(fn() or [])
        except Exception as exc:  # noqa: BLE001 - a file a rule cannot read or parse is a failure of that rule
            problems = [f"{type(exc).__name__}: {' '.join(str(exc).split())[:300]}"]
        RESULTS.append((title, problems))
        return fn

    return wrap


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def read_bytes(rel: str) -> bytes:
    return (ROOT / rel).read_bytes()


def exists(rel: str) -> bool:
    return (ROOT / rel).exists()


def own_files() -> list[str]:
    """Files we author: everything outside ui/ (tracked or new, never ignored build output)."""
    try:
        out = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files", "-co", "--exclude-standard", "-z"],
            check=True, capture_output=True,
        ).stdout.decode("utf-8")
        files = [f for f in out.split("\0") if f]
    except (OSError, subprocess.CalledProcessError):
        skip = {".git", "ui", "dist", "target", "__pycache__", "node_modules"}
        files = [
            str(p.relative_to(ROOT)).replace("\\", "/")
            for p in ROOT.rglob("*")
            if p.is_file() and not (set(p.relative_to(ROOT).parts) & skip)
        ]
    return sorted(f for f in files if not f.startswith("ui/") and (ROOT / f).is_file())


def is_text(rel: str) -> bool:
    return b"\0" not in read_bytes(rel)[:8192]


def code_lines(rel: str) -> list[tuple[int, str]]:
    """Lines that are not whole-line comments (#, //, ;, rem, ::)."""
    out = []
    for n, line in enumerate(read(rel).splitlines(), 1):
        s = line.strip()
        if not s or s.startswith(("#", "//", ";", "::")) or re.match(r"(?i)^@?rem(\s|$)", s):
            continue
        out.append((n, line))
    return out


def strip_jsonc(text: str) -> str:
    """Remove // and /* */ comments and trailing commas outside strings."""
    out, i, n, in_str = [], 0, len(text), False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1]); i += 2; continue
            if c == '"':
                in_str = False
            i += 1
        elif c == '"':
            in_str = True; out.append(c); i += 1
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            assert end != -1, "unterminated /* comment"
            i = end + 2
        else:
            out.append(c); i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def load_yaml(rel: str):
    try:
        import yaml  # type: ignore
    except ModuleNotFoundError:
        ruby = shutil.which("ruby")
        assert ruby, "need PyYAML (pip install pyyaml) or ruby to parse YAML"
        out = subprocess.run(
            [ruby, "-ryaml", "-rjson", "-e", "puts JSON.generate(YAML.safe_load(File.read(ARGV[0]), aliases: true))", str(ROOT / rel)],
            check=True, capture_output=True, text=True,
        ).stdout
        data = json.loads(out)
        if isinstance(data, dict) and "true" in data and "on" not in data:
            data["on"] = data.pop("true")  # YAML 1.1 reads the key `on` as a boolean
        return data
    data = yaml.safe_load(read(rel))
    if isinstance(data, dict) and True in data and "on" not in data:
        data["on"] = data.pop(True)
    return data


def ini_section(text: str, section: str) -> dict[str, str]:
    values, current = {}, None
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            current = s[1:-1]
        elif current == section and "=" in s and not s.startswith(";"):
            k, v = s.split("=", 1)
            values[k.strip()] = v.strip()
    return values


# ──────────────────────────────────────────────────────────────────────────────
# Rules
# ──────────────────────────────────────────────────────────────────────────────
def run_rules() -> None:
    files = own_files()
    workflows = sorted(f for f in files if re.fullmatch(r"\.github/workflows/[^/]+\.ya?ml", f))
    batch = [f for f in files if f.lower().endswith((".bat", ".cmd"))]
    shell = [f for f in files if f.endswith((".sh", ".command"))]
    powershell = [f for f in files if f.lower().endswith(".ps1")]
    W = "deploy/windows/"

    @rule("Required bundle, harness and supply-chain files are present")
    def _():
        required = [
            ".gitattributes", "LICENSE",
            W + P["iss"], W + "Build-ArcNave-Desktop.ps1", W + "Build-ArcNave-Desktop.bat", W + "README.txt",
            W + "cli-sha256.txt", W + "upstream-version.txt",
            W + "arcnave-gcloud.env.example", W + "arcnave-lan.env.example",
            *[W + name for name in LAUNCHERS],
            "deploy/macos/build-dmg.sh", "deploy/macos/Install-ArcSand.command", "deploy/macos/README.txt",
            "deploy/ui-tree.sha256",
            "harness/config/opencode.jsonc", "harness/config/AGENTS.md",
            "harness/plugins/session-sandbox/index.ts", "harness/plugins/session-sandbox/arcsand.ts",
            "harness/sandbox/install.sh", "harness/sandbox/install-opencode.sh", "harness/sandbox/opencode-cli.sha256",
            "harness/sandbox/run-server.sh", "harness/sandbox/Dockerfile",
            "harness/windows/start-ui.ps1", "harness/windows/wsl-bootstrap.sh", "harness/windows/install-windows.ps1",
            "harness/tests/arcsand-backend/run.sh", "harness/tests/arcsand-backend/unit.ts",
            "scripts/sync-ui.sh", "scripts/update-cli-pins.sh", "scripts/verify-deploy.py", "scripts/" + P["verify_script"],
            *P["extra_files"],
        ]
        return [f"missing {rel}" for rel in required if not (ROOT / rel).is_file()]

    @rule("YAML, TOML and JSON(C) files parse")
    def _():
        problems = []
        for rel in workflows:
            try:
                assert isinstance(load_yaml(rel), dict), "not a mapping"
            except Exception as exc:  # noqa: BLE001 - report any parser error
                problems.append(f"{rel}: {exc}")
        assert len(workflows) >= 4, f"expected at least 4 workflows, found {len(workflows)}"
        for rel in ("ui/packages/desktop/rust-toolchain.toml", "ui/packages/desktop/Cargo.toml",
                    "ui/packages/desktop/crates/win-install/Cargo.toml"):
            try:
                tomllib.loads(read(rel))
            except Exception as exc:  # noqa: BLE001
                problems.append(f"{rel}: {exc}")
        for rel in files:
            if rel.endswith((".json", ".jsonc")):
                try:
                    json.loads(strip_jsonc(read(rel)))
                except Exception as exc:  # noqa: BLE001
                    problems.append(f"{rel}: {exc}")
        return problems

    @rule("Shell scripts pass bash -n")
    def _():
        problems = []
        assert len(shell) >= 8, f"only {len(shell)} shell scripts found"
        for rel in shell:
            r = subprocess.run(["bash", "-n", str(ROOT / rel)], capture_output=True, text=True)
            if r.returncode != 0:
                problems.append(f"{rel}: {r.stderr.strip().splitlines()[-1] if r.stderr.strip() else 'syntax error'}")
        return problems

    @rule("Line endings: CRLF for .bat/.cmd/.ps1/.iss and Windows text, LF for shell scripts and pin files")
    def _():
        problems = []
        attrs = read(".gitattributes")
        for needle in ("*.bat", "*.cmd", "*.ps1", "*.iss", "*.sh", "*.command", "*.sha256"):
            want = "eol=crlf" if needle in ("*.bat", "*.cmd", "*.ps1", "*.iss") else "eol=lf"
            if not re.search(r"(?m)^" + re.escape(needle) + r"\s+text\s+" + want + r"\s*$", attrs):
                problems.append(f".gitattributes: missing `{needle} text {want}`")
        crlf = batch + powershell + [f for f in files if f.endswith(".iss")] + [
            f for f in files if f == W + "README.txt" or (f.startswith(W) and f.endswith(".env.example"))]
        for rel in crlf:
            data = read_bytes(rel)
            if data.count(b"\n") != data.count(b"\r\n") or data.count(b"\r") != data.count(b"\r\n"):
                problems.append(f"{rel}: must use CRLF line endings on every line")
            elif not data.endswith(b"\r\n"):
                problems.append(f"{rel}: last line has no line ending")
        lf = shell + [f for f in files if f.endswith((".sha256", ".py", ".ts", ".yml", ".jsonc", ".sql"))] + [
            W + "cli-sha256.txt", W + "upstream-version.txt", "harness/sandbox/Dockerfile"]
        for rel in lf:
            if exists(rel) and b"\r" in read_bytes(rel):
                problems.append(f"{rel}: contains CR characters (must be LF only)")
        for rel in ("deploy/macos/build-dmg.sh", "deploy/macos/Install-ArcSand.command", "harness/sandbox/install-opencode.sh"):
            if exists(rel) and not (ROOT / rel).stat().st_mode & 0o100:
                problems.append(f"{rel}: must be executable")
        return problems

    @rule("Batch files: pure ASCII, no parenthesised blocks, safe delayed expansion, `call` for .cmd tools")
    def _():
        problems = []
        assert len(batch) >= 7, f"only {len(batch)} batch files found"
        for rel in batch:
            data = read_bytes(rel)
            for n, raw in enumerate(data.split(b"\r\n"), 1):
                if any(b > 0x7E or (b < 0x20 and b != 0x09) for b in raw):
                    problems.append(f"{rel}:{n}: non-ASCII or control character (cmd.exe reads batch files in the OEM code page)")
            text = data.decode("ascii", errors="replace")
            delayed = re.search(r"(?i)\bEnableDelayedExpansion\b", text) is not None
            for n, line in code_lines(rel):
                bare = re.sub(r'"[^"]*"', '""', line)  # ignore quoted strings
                bare = bare.replace("^(", "").replace("^)", "")
                command = bare.strip().lstrip("@").strip()
                is_echo = re.match(r"(?i)^(echo\b|echo\.|title\b)", command) is not None
                # Parenthesised blocks are where `)` in text, and %VAR% read at parse time, break.
                if re.search(r"(?i)\b(do|else)\s*\(", bare) or re.match(r"(?i)^\s*@?if\b[^()]*\s\(", bare) \
                        or (not is_echo and (bare.rstrip().endswith("(") or bare.lstrip().startswith(")"))):
                    problems.append(f"{rel}:{n}: parenthesised command block (use goto/labels; text containing `)` breaks blocks)")
                if is_echo and re.search(r"(?<!\^)[<>|&]", command.split(None, 1)[1] if " " in command else ""):
                    problems.append(f"{rel}:{n}: unescaped < > | & in echo/title text")
                if re.search(r"(?i)(^|[&|]\s*)\s*@?(gcloud|npm|npx|az|code)\b", bare) and not is_echo:
                    problems.append(f"{rel}:{n}: .cmd tool invoked without `call` (the script would never return)")
                if delayed:
                    if re.sub(r"![A-Za-z_][A-Za-z0-9_]*(:[^!\r\n]*)?!", "", line).count("!"):
                        problems.append(f"{rel}:{n}: literal `!` with delayed expansion enabled (it is silently removed)")
                elif re.search(r"![A-Za-z_][A-Za-z0-9_]*!", line):
                    problems.append(f"{rel}:{n}: !VAR! used without `setlocal EnableDelayedExpansion`")
        return problems

    @rule(f"One default port ({DEFAULT_PORT}) everywhere, overridable with ARCNAVE_PORT / OPENCODE_PORT")
    def _():
        problems = []
        for name in LAUNCHERS:
            text = read(W + name)
            defaults = re.findall(r'(?im)^\s*set\s+"(\w*PORT\w*)=(\d+)"', text)
            if not defaults or any(v != DEFAULT_PORT for _, v in defaults):
                problems.append(f"{W}{name}: default port assignments must all be {DEFAULT_PORT}, found {defaults}")
            for var in ("ARCNAVE_PORT", "OPENCODE_PORT"):
                if not re.search(rf'(?im)^\s*if defined {var} set "LOCAL_PORT=%{var}%"', text):
                    problems.append(f"{W}{name}: does not honour {var}")
            if text.find("if defined OPENCODE_PORT") > text.find("if defined ARCNAVE_PORT"):
                problems.append(f"{W}{name}: ARCNAVE_PORT must take precedence over OPENCODE_PORT")
        expr = "${ARCNAVE_PORT:-${OPENCODE_PORT:-" + DEFAULT_PORT + "}}"
        for rel in ("harness/sandbox/run-server.sh", "harness/windows/wsl-bootstrap.sh"):
            if expr not in read(rel):
                problems.append(f"{rel}: port default must be {expr}")
        ps = read("harness/windows/start-ui.ps1")
        if not re.search(r"(?m)^\$port = " + DEFAULT_PORT + r"\s*$", ps) or "$env:ARCNAVE_PORT, $env:OPENCODE_PORT" not in ps:
            problems.append("harness/windows/start-ui.ps1: must default to 4096 and honour ARCNAVE_PORT, then OPENCODE_PORT")
        stale = re.compile(r"\b(49152|4097|3000|8787|14096)\b")
        for rel in [W + n for n in LAUNCHERS] + ["harness/windows/start-ui.ps1", "harness/sandbox/run-server.sh"]:
            for n, line in code_lines(rel):
                if stale.search(line):
                    problems.append(f"{rel}:{n}: unexpected port literal")
        return problems

    @rule("No personal cloud identifiers; GCloud launcher takes its settings from arcnave-gcloud.env")
    def _():
        problems = []
        # Auto-generated GCP project IDs look like project-<8 hex>-<3-4 hex>-<...>.
        personal = re.compile(r"project-[0-9a-f]{8}-[0-9a-f]{3,4}-")
        for rel in files:
            if not is_text(rel):
                continue
            for n, line in enumerate(read_bytes(rel).decode("utf-8", errors="replace").splitlines(), 1):
                if personal.search(line):
                    problems.append(f"{rel}:{n}: hardcoded GCP project ID")
        for rel in files:
            if rel.startswith((W, "harness/windows/")) or (rel.startswith("harness/") and rel.endswith(".bat")):
                text = read_bytes(rel).decode("utf-8", errors="replace")
                for needle in ("arcnave-gpu", "europe-north1"):
                    if needle in text:
                        problems.append(f"{rel}: personal VM name/zone `{needle}`")
        bat = read(W + "Start-ArcNave-GCloud.bat")
        for var in ("VM_PROJECT", "VM_ZONE", "VM_NAME"):
            if not re.search(rf'(?im)^\s*set "{var}="\s*$', bat):
                problems.append(f"{W}Start-ArcNave-GCloud.bat: {var} must be empty by default")
        for needle in ("arcnave-gcloud.env", "your-gcp-project-id", ":missing_settings", "set /p"):
            if needle not in bat:
                problems.append(f"{W}Start-ArcNave-GCloud.bat: missing `{needle}` (env file / prompt / refusal path)")
        example = read(W + "arcnave-gcloud.env.example")
        if "VM_PROJECT=your-gcp-project-id" not in example:
            problems.append(f"{W}arcnave-gcloud.env.example: must carry the placeholder VM_PROJECT=your-gcp-project-id")
        return problems

    @rule(f"Windows installer identity is {P['name']}'s own (AppId {P['app_id']})")
    def _():
        problems = []
        scripts = [f for f in files if f.endswith(".iss")]
        if scripts != [W + P["iss"]]:
            problems.append(f"exactly one Inno Setup script expected ({W}{P['iss']}), found {scripts}")
        if any(f.startswith("harness/windows/inno-setup/") for f in files):
            problems.append("harness/windows/inno-setup/ must stay removed (its AppId and folder collided with the unified installer)")
        text = read(W + P["iss"])
        setup = ini_section(text, "Setup")
        want = {
            "AppId": P["app_id"],
            "AppName": P["name"],
            "AppPublisher": "ArcNave",
            "AppVersion": "@VERSION@",
            "DefaultDirName": "{localappdata}\\Programs\\" + P["name"],
            "OutputBaseFilename": P["name"] + "-@VERSION@-Windows-x64-Setup",
            "LicenseFile": "payload\\LICENSE.txt",
            "CloseApplications": "yes",
            "PrivilegesRequired": "lowest",
            "UninstallDisplayIcon": "{app}\\" + P["exe_stem"] + ".exe",
        }
        for key, value in want.items():
            if setup.get(key) != value:
                problems.append(f"{P['iss']}: [Setup] {key} must be `{value}`, found `{setup.get(key)}`")
        for key in ("AppPublisherURL", "AppSupportURL"):
            if f"https://github.com/sabarisv15/{P['repo']}" not in setup.get(key, ""):
                problems.append(f"{P['iss']}: [Setup] {key} must point at sabarisv15/{P['repo']}")
        for section in ("Files", "Icons", "Run", "UninstallRun", "UninstallDelete"):
            if f"[{section}]" not in text:
                problems.append(f"{P['iss']}: missing [{section}] section")
        for needle in (f"{{app}}\\{P['exe_stem']}.exe", 'Source: "payload\\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs',
                       "sandbox\\installers\\install-windows.bat", "sandbox\\installers\\stop-windows.bat", "--tab-layout vertical",
                       'Type: filesandordirs; Name: "{app}\\harness"', 'Type: filesandordirs; Name: "{app}\\sandbox"'):
            if needle not in text:
                problems.append(f"{P['iss']}: missing `{needle}`")
        other = [v for k, v in PRODUCTS.items() if v is not P][0]
        for needle in (other["app_id"], "Programs\\" + other["name"] + "\n", other["exe_stem"] + ".exe"):
            if needle in text.replace("\r\n", "\n"):
                problems.append(f"{P['iss']}: contains the other product's identity `{needle.strip()}`")
        return problems

    @rule("Build scripts: cargo --locked, product identity injected, pinned CLI digest, pinned ArcSand ref")
    def _():
        problems = []
        ps = read(W + "Build-ArcNave-Desktop.ps1")
        sh = read("deploy/macos/build-dmg.sh")
        for rel, text in ((W + "Build-ArcNave-Desktop.ps1", ps), ("deploy/macos/build-dmg.sh", sh)):
            builds = [l for l in text.splitlines() if re.match(r"\s*cargo\s+build\b", l)]
            if not builds or any("--locked" not in l for l in builds):
                problems.append(f"{rel}: every cargo build must pass --locked")
            for needle in ("cli-sha256.txt", "ARCNAVE_PRODUCT_ID", "ARCNAVE_APP_NAME", P["product_id"], "SHA-256 mismatch",
                           "install-templates.txt", "opencode-cli.version"):
                if needle not in text:
                    problems.append(f"{rel}: missing `{needle}`")
            if re.search(r"\.\.[\\/]+arcsand\b", text):
                problems.append(f"{rel}: implicit sibling ../arcsand fallback is not allowed")
            if re.search(r"(?i)arcsand(_|)ref[^\n]*\b(main|master|latest)\b", "\n".join(l for l in text.splitlines() if not l.strip().startswith("#"))):
                problems.append(f"{rel}: ArcSand must default to a release tag, not a branch")
        if f'[string]$ArcSandRef = "{ARCSAND_REF}"' not in ps:
            problems.append(f"Build-ArcNave-Desktop.ps1: -ArcSandRef must default to {ARCSAND_REF}")
        if 'ARCSAND_REF="${ARCSAND_REF:-' + ARCSAND_REF + '}"' not in sh:
            problems.append(f"build-dmg.sh: ARCSAND_REF must default to {ARCSAND_REF}")
        if f'$ProductName      = "{P["name"]}"' not in ps or f'$InnoScript       = "{P["iss"]}"' not in ps \
                or f'$SandboxTemplates = "{P["sandbox_template"]}"' not in ps:
            problems.append("Build-ArcNave-Desktop.ps1: product identity block does not match this product")
        if f'PRODUCT_NAME="{P["name"]}"' not in sh or f'SANDBOX_TEMPLATES="{P["sandbox_template"]}"' not in sh:
            problems.append("build-dmg.sh: product identity block does not match this product")
        for needle in ("Contents/Resources", "$RES/harness", "$RES/sandbox", "$EXE_STEM-CLI", "Install-ArcSand.command", "opencode-darwin-arm64.zip"):
            if needle not in sh:
                problems.append(f"build-dmg.sh: missing `{needle}`")
        cmd = read("deploy/macos/Install-ArcSand.command")
        for needle in (f'PRODUCT_NAME="{P["name"]}"', "Library/Application Support/${PRODUCT_NAME}/sandbox", "install-mac.command", ".env"):
            if needle not in cmd:
                problems.append(f"Install-ArcSand.command: missing `{needle}`")
        return problems

    @rule("Runtime CLI digests are pinned, consistent and match upstream-version.txt")
    def _():
        problems = []
        a, b = read_bytes(W + "cli-sha256.txt"), read_bytes("harness/sandbox/opencode-cli.sha256")
        if a != b:
            problems.append("deploy/windows/cli-sha256.txt and harness/sandbox/opencode-cli.sha256 differ (run scripts/update-cli-pins.sh)")
        version = read(W + "upstream-version.txt").strip()
        if not re.fullmatch(r"v\d+\.\d+\.\d+", version):
            problems.append(f"upstream-version.txt: `{version}` is not vX.Y.Z")
        text = a.decode("ascii")
        pinned = re.findall(r"(?m)^# version:\s*(v[0-9.]+)\s*$", text)
        if pinned != [version]:
            problems.append(f"cli-sha256.txt pins {pinned} but upstream-version.txt says {version}")
        digests = dict((name, sha) for sha, name in re.findall(r"(?m)^([0-9a-f]{64})  (\S+)$", text))
        for asset in CLI_ASSETS:
            if asset not in digests:
                problems.append(f"cli-sha256.txt: no SHA-256 for {asset}")
        if len(set(digests.values())) != len(digests):
            problems.append("cli-sha256.txt: two assets share one digest")
        return problems

    @rule("No pipe-to-shell installers; the runtime CLI is installed only through the pinned installer")
    def _():
        problems = []
        pipe = re.compile(r"\b(curl|wget)\b[^\n]*\|\s*(sudo\s+)?(-E\s+)?(ba|z|da)?sh\b|\b(iwr|irm|Invoke-WebRequest|Invoke-RestMethod)\b[^\n]*\|\s*(iex|Invoke-Expression)\b", re.I)
        for rel in files:
            if rel == "scripts/verify-deploy.py" or not is_text(rel) or rel.endswith(".md"):
                continue
            for n, line in code_lines(rel):
                if pipe.search(line):
                    problems.append(f"{rel}:{n}: downloads a script and pipes it into a shell")
                if "opencode.ai/v2/install" in line or re.search(r"opencode\.ai/install\b", line):
                    problems.append(f"{rel}:{n}: unpinned OpenCode install script")
        for rel in ("harness/sandbox/install.sh", "harness/sandbox/Dockerfile", "harness/windows/wsl-bootstrap.sh"):
            if "install-opencode.sh" not in read(rel):
                problems.append(f"{rel}: must install the runtime through sandbox/install-opencode.sh")
        installer = read("harness/sandbox/install-opencode.sh")
        for needle in ("opencode-cli.sha256", "SHA-256 mismatch", "--proto", "https://github.com/anomalyco/opencode/releases/download"):
            if needle not in installer:
                problems.append(f"install-opencode.sh: missing `{needle}`")
        for n, line in code_lines("harness/windows/wsl-bootstrap.sh"):
            if re.search(r"service[ _]set\b", line) and re.search(r"\|\|\s*(true|:)\s*($|[;#)])", line):
                problems.append(f"harness/windows/wsl-bootstrap.sh:{n}: `opencode service set` failure is swallowed")
        if "service_set()" not in read("harness/windows/wsl-bootstrap.sh"):
            problems.append("harness/windows/wsl-bootstrap.sh: service_set helper (fails loudly) is missing")
        return problems

    @rule("Workflows: actions pinned to commit SHAs, least privilege, pinned ArcSand, --locked compile gate")
    def _():
        problems = []
        for rel in workflows:
            text = read(rel)
            data = load_yaml(rel)
            if data.get("permissions") != {"contents": "read"}:
                problems.append(f"{rel}: top-level permissions must be exactly `contents: read`")
            uses = re.findall(r"(?m)^\s*(?:-\s*)?uses:\s*(\S+)(.*)$", text)
            if not uses:
                problems.append(f"{rel}: no `uses:` steps found")
            for ref, tail in uses:
                if ref.startswith("./"):
                    continue
                if not re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", ref):
                    problems.append(f"{rel}: `{ref}` is not pinned to a full commit SHA")
                elif not re.search(r"#\s*v\d+(\.\d+)*", tail):
                    problems.append(f"{rel}: `{ref}` needs a trailing `# vX.Y.Z` comment naming the release")
            if re.search(r"(?m)^\s*(?:-\s*)?uses:[^\n]*@(v\d|main|master)", text):
                problems.append(f"{rel}: action referenced by tag or branch")
            if "scripts/" + P["verify_script"] not in text:
                problems.append(f"{rel}: does not run scripts/{P['verify_script']}")
            jobs = data.get("jobs") or {}
            for job_name, job in jobs.items():
                if "timeout-minutes" not in job:
                    problems.append(f"{rel}: job `{job_name}` has no timeout-minutes")
                for step in job.get("steps", []):
                    with_ = step.get("with") or {}
                    if with_.get("repository") == "sabarisv15/arcsand":
                        if with_.get("ref") != "${{ env.ARCSAND_REF }}" or with_.get("persist-credentials") is not False:
                            problems.append(f"{rel}: ArcSand checkout must use ref ${{{{ env.ARCSAND_REF }}}} and persist-credentials: false")
        for name in ("build-windows-desktop.yml", "build-macos-desktop.yml"):
            rel = ".github/workflows/" + name
            text, data = read(rel), load_yaml(rel)
            default = (((data.get("on") or {}).get("workflow_dispatch") or {}).get("inputs") or {}).get("arcsand_ref", {}).get("default")
            if default != ARCSAND_REF:
                problems.append(f"{rel}: arcsand_ref must default to {ARCSAND_REF}, found {default}")
            if (data.get("env") or {}).get("ARCSAND_REF") != "${{ inputs.arcsand_ref || '" + ARCSAND_REF + "' }}":
                problems.append(f"{rel}: env ARCSAND_REF must fall back to {ARCSAND_REF}")
            if "'main'" in text or '"main"' in text:
                problems.append(f"{rel}: must not reference the ArcSand main branch")
            if "[0-9a-f]{40}" not in text:
                problems.append(f"{rel}: must reject arcsand_ref values that are not a tag or a full SHA")
            if "sabarisv15/arcsand" not in text:
                problems.append(f"{rel}: ArcSand checkout is missing")
        win = read(".github/workflows/build-windows-desktop.yml")
        if "./deploy/windows/Build-ArcNave-Desktop.ps1 -ArcSandDir dist/arcsand" not in win:
            problems.append("build-windows-desktop.yml: must build through Build-ArcNave-Desktop.ps1 -ArcSandDir dist/arcsand")
        mac = read(".github/workflows/build-macos-desktop.yml")
        if "bash deploy/macos/build-dmg.sh" not in mac or "ARCSAND_DIR: dist/arcsand" not in mac:
            problems.append("build-macos-desktop.yml: must build through deploy/macos/build-dmg.sh with ARCSAND_DIR=dist/arcsand")
        if re.search(r"\bcargo\s+build\b(?![^\n]*--locked)", mac + win):
            problems.append("build workflows: inline cargo build without --locked")
        verify = load_yaml(".github/workflows/verify.yml")
        envs = [s.get("env") or {} for j in (verify.get("jobs") or {}).values() for s in j.get("steps", [])]
        if not any(e.get("ARCNAVE_VERIFY_CARGO") == "required" and e.get("ARCNAVE_VERIFY_PWSH") == "required" for e in envs):
            problems.append("verify.yml: the verifier must run with ARCNAVE_VERIFY_CARGO=required and ARCNAVE_VERIFY_PWSH=required")
        prep = read(".github/workflows/prepare-opencode.yml")
        rm, co = prep.find("rm -rf ui/packages/desktop"), prep.find("git checkout-index")
        if rm == -1 or co == -1 or rm > co:
            problems.append("prepare-opencode.yml: `rm -rf ui/packages/desktop` must run before `git checkout-index`")
        if re.search(r"checkout-index\s+-a\b[^\n]*--\s+\S", prep):
            problems.append("prepare-opencode.yml: `git checkout-index -a -- <path>` is rejected by git")
        for needle in ("ARCNAVE_VERIFY_CARGO=required", "scripts/update-cli-pins.sh", "harness/sandbox/opencode-cli.sha256"):
            if needle not in prep:
                problems.append(f"prepare-opencode.yml: missing `{needle}`")
        if prep.find("scripts/update-cli-pins.sh") > prep.find("scripts/" + P["verify_script"]):
            problems.append("prepare-opencode.yml: CLI pins must be refreshed before the verifier runs")
        return problems

    @rule(f"Harness: session-sandbox plugin (Bubblewrap + ArcSand backends), {P['skills']} skills, bundled-skill permissions")
    def _():
        problems = []
        index = read("harness/plugins/session-sandbox/index.ts")
        for needle in ('"bwrap"', '"--die-with-parent"', '"--unshare-pid"', '"--new-session"', '"--overlay-src"', '"--ro-bind"',
                       "OPENCODE_SESSION_BWRAP", 'from "./arcsand.ts"', "ARCSAND_REQUIRED", "ARCSAND_ALLOW_HOST_FALLBACK",
                       f'const ARCSAND_DEFAULT_TEMPLATE = "{P["plugin_template"]}"'):
            if needle not in index:
                problems.append(f"session-sandbox/index.ts: missing `{needle}`")
        client = read("harness/plugins/session-sandbox/arcsand.ts")
        for needle in ("ARCSAND_URL", "ARCSAND_API_TOKEN", "/healthz", "not run on the host", "127.0.0.1:8085"):
            if needle not in client:
                problems.append(f"session-sandbox/arcsand.ts: missing `{needle}`")
        skills = sorted(p.parent.name for p in (ROOT / "harness/skills").glob("*/SKILL.md"))
        if len(skills) != P["skills"]:
            problems.append(f"harness/skills: expected {P['skills']} skills with SKILL.md, found {len(skills)}")
        dirs = sorted(p.name for p in (ROOT / "harness/skills").iterdir() if p.is_dir())
        if dirs != skills:
            problems.append(f"harness/skills: folders without SKILL.md: {sorted(set(dirs) - set(skills))}")
        configs = sorted(f for f in files if re.fullmatch(r"harness/config/opencode[^/]*\.jsonc", f))
        assert configs, "no harness/config/opencode*.jsonc found"
        for rel in configs:
            rules = json.loads(strip_jsonc(read(rel))).get("permissions")
            flat = json.dumps(rules)
            for action, effect in (("external_directory", "allow"), ("read", "allow"), ("edit", "deny")):
                want = {"action": action, "resource": "*/harness/config/skills/*", "effect": effect}
                if json.dumps(want) not in flat:
                    problems.append(f"{rel}: missing permission rule {want}")
        return problems

    @rule("Desktop source hygiene: dead crates and stubs stay removed, product identity and sidecar wiring present")
    def _():
        problems = []
        desktop = ROOT / "ui/packages/desktop"
        lock = (desktop / "Cargo.lock").read_text(encoding="utf-8")
        for name in ("opencode-feature-egg", "opencode-feature-dictation", "hex-client"):
            if re.search(rf'(?m)^name = "{re.escape(name)}"$', lock):
                problems.append(f"Cargo.lock still contains the removed package {name}")
        dead_names = {"dictation.rs", "egg.rs", "free_limit.rs", "go_limit.rs", "go_limit", "free_limit"}
        dead_mod = re.compile(r"\b(?:mod|crate::|super::|self::)\s*(dictation|egg|go_limit|free_limit)\b|\bopencode_feature_(egg|dictation)\b|\bhex_client\b")
        sources = 0
        for top in ("apps", "crates", "features", "plugins"):
            for path in (desktop / top).rglob("*"):
                rel = path.relative_to(ROOT)
                if "target" in rel.parts:
                    continue
                if path.name in dead_names:
                    problems.append(f"{rel}: removed stub/module is back")
                if path.suffix == ".rs" and path.is_file():
                    sources += 1
                    text = path.read_text(encoding="utf-8", errors="replace")
                    hit = dead_mod.search(text)
                    if hit:
                        problems.append(f"{rel}: references removed module `{hit.group(0)}`")
        assert sources > 500, f"only {sources} Rust sources scanned"
        build_rs = (desktop / "crates/win-install/build.rs").read_text(encoding="utf-8")
        for needle in ('setting("ARCNAVE_PRODUCT_ID", "in.arcnave.desktop")', 'setting("ARCNAVE_APP_NAME", "ArcNave")'):
            if needle not in build_rs:
                problems.append(f"crates/win-install/build.rs: missing `{needle}` (build-time product identity with ArcNave defaults)")
        shell_env = (desktop / "apps/desktop/src/workspace/servers/sidecar/shell_env.rs").read_text(encoding="utf-8")
        for needle in ("ARCNAVE_HARNESS_DIR", "OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG", "ARCSAND_URL", "apply_bundled_harness"):
            if needle not in shell_env:
                problems.append(f"sidecar/shell_env.rs: missing `{needle}` (bundled harness wiring)")
        menu = (desktop / "apps/desktop/src/shell/menus/app_menu.rs").read_text(encoding="utf-8")
        for needle in ("https://github.com/sabarisv15/arcnave#documentation", "https://github.com/sabarisv15/arcnave/issues"):
            if needle not in menu:
                problems.append(f"shell/menus/app_menu.rs: missing `{needle}`")
        return problems

    @rule("Documentation references point at files that exist")
    def _():
        problems = []
        docs = [f for f in files if f.endswith(".md") and not f.startswith("harness/skills/")] + [W + "README.txt", "deploy/macos/README.txt"]
        link = re.compile(r"\[[^\]]*\]\(([^)#\s]+)(?:#[^)]*)?\)")
        path_token = re.compile(r"(?<![\w./\\{}$<>*-])((?:harness|deploy|scripts|docs|sandbox|windows|\.github)/[\w./-]+\.(?:sh|ps1|bat|md|py|ts|jsonc|iss|sql|txt|command|yml|sha256))(?![\w/*-])")
        for rel in docs:
            if not exists(rel):
                continue
            base = (ROOT / rel).parent
            for n, line in enumerate(read(rel).splitlines(), 1):
                for target in link.findall(line):
                    if re.match(r"^[a-z][a-z0-9+.-]*:", target) or target.startswith("/"):
                        continue
                    if not (base / target).exists() and not (ROOT / target).exists():
                        problems.append(f"{rel}:{n}: link target `{target}` does not exist")
                for token in path_token.findall(line):
                    candidates = [ROOT / token, base / token, ROOT / "harness" / token]
                    if not any(c.exists() for c in candidates):
                        problems.append(f"{rel}:{n}: `{token}` does not exist")
        return problems


def main() -> int:
    global ROOT, P
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--product", required=True, choices=sorted(PRODUCTS))
    ap.add_argument("--root", default=str(pathlib.Path(__file__).resolve().parent.parent))
    args = ap.parse_args()
    ROOT = pathlib.Path(args.root).resolve()
    P = PRODUCTS[args.product]
    run_rules()
    failed = 0
    for title, problems in RESULTS:
        if problems:
            failed += 1
            print(f"[FAIL] {title}")
            for p in problems[:25]:
                print(f"         - {p}")
            if len(problems) > 25:
                print(f"         ... and {len(problems) - 25} more")
        else:
            print(f"[PASS] {title}")
    print(f"       {len(RESULTS) - failed}/{len(RESULTS)} deploy rules passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
