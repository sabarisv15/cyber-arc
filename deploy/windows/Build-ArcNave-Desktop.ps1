# ==============================================================================
# Build the Cyber-Arc unified bundle on Windows x64: Desktop UI + Cyber-Arc Harness + ArcSand
# Output:
#   dist\Cyber-Arc-Desktop-Windows-x64\   (CyberArc.exe + CyberArc-CLI.exe + fonts + harness\ + sandbox\)
#   dist\Cyber-Arc-Desktop-Windows-x64.zip
#   dist\Cyber-Arc-<VERSION>-Windows-x64-Setup.exe (when Inno Setup 6 is installed)
#
# Supply chain:
#   - cargo runs with --locked, so the build fails instead of silently changing Cargo.lock.
#   - The OpenCode runtime CLI is downloaded from a fixed, versioned URL and must match the
#     SHA-256 pinned in deploy\windows\cli-sha256.txt (or pass -CliZip for an offline copy,
#     which is verified against the same pin).
#   - ArcSand is cloned at a pinned tag (-ArcSandRef, default v1.0.0). A local checkout is only
#     used when you pass -ArcSandDir explicitly; there is no implicit sibling-folder fallback.
# ==============================================================================
param(
    [switch]$SkipInstaller,
    [switch]$SkipSandbox,
    [string]$ArcSandDir = "",
    [string]$ArcSandRepo = "https://github.com/sabarisv15/arcsand.git",
    [string]$ArcSandRef = "v1.0.0",
    # Offline copy of opencode-windows-x64-baseline.zip (still verified against cli-sha256.txt).
    [string]$CliZip = "",
    # Already-built desktop binary to package instead of compiling (CI re-packaging, tests).
    [string]$DesktopExe = ""
)

$ErrorActionPreference = "Stop"

# ---- Product identity: the only block that differs between ArcNave and Cyber-Arc ----
$ProductName      = "Cyber-Arc"            # Display name, window title, install folder
$ExeStem          = "CyberArc"           # <ExeStem>.exe and <ExeStem>-CLI.exe
$ProductId        = "in.arcnave.cyber-arc"   # Build-time ARCNAVE_PRODUCT_ID (app ID, data folder, single-instance lock)
$InnoScript       = "CyberArc.iss"
$SandboxTemplates = "cyber"            # ArcSand template image(s) the sandbox installer prepares
# -------------------------------------------------------------------------------------

$CliAsset = "opencode-windows-x64-baseline.zip"
$Version = (Get-Content (Join-Path $PSScriptRoot "upstream-version.txt") -Raw).Trim().TrimStart('v')
if ($Version -notmatch '^\d+\.\d+\.\d+$') { throw 'Invalid desktop version in upstream-version.txt' }

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$DesktopDir = Join-Path $RepoRoot "ui\packages\desktop"
$HarnessDir = Join-Path $RepoRoot "harness"
$DistDir = Join-Path $RepoRoot "dist"
$StageDir = Join-Path $DistDir "$ProductName-Desktop-Windows-x64"
$ZipPath = Join-Path $DistDir "$ProductName-Desktop-Windows-x64.zip"
$WorkDir = Join-Path $DistDir "build-$Version"

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Building $ProductName Unified Bundle for Windows (x64) v$Version" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

# 0. Resolve the pinned SHA-256 of the runtime CLI before spending time on the build
$PinFile = Join-Path $PSScriptRoot "cli-sha256.txt"
if (-not (Test-Path $PinFile)) { throw "Missing pinned CLI digest file: $PinFile" }
$PinLines = @(Get-Content $PinFile)
$PinVersion = ""
foreach ($line in $PinLines) {
    if ($line -match '^#\s*version:\s*v(\d+\.\d+\.\d+)\s*$') { $PinVersion = $Matches[1]; break }
}
if ($PinVersion -ne $Version) {
    throw "cli-sha256.txt pins v$PinVersion but upstream-version.txt says v$Version. Update the pinned digests first."
}
$ExpectedCliHash = ""
foreach ($line in $PinLines) {
    if ($line -match '^([0-9a-f]{64})\s+\*?(\S+)\s*$' -and $Matches[2] -eq $CliAsset) { $ExpectedCliHash = $Matches[1]; break }
}
if (-not $ExpectedCliHash) { throw "No pinned SHA-256 for $CliAsset in $PinFile" }

# 1. Build (or accept) the desktop binary
if ($DesktopExe) {
    if (-not (Test-Path $DesktopExe)) { throw "Desktop binary not found: $DesktopExe" }
    $BuiltExe = (Resolve-Path $DesktopExe).Path
    Write-Host "[1/5] Using prebuilt desktop binary: $BuiltExe"
    Write-Host "[2/5] Skipping compilation (-DesktopExe)."
} else {
    if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
        Write-Host "[ERROR] Rust (rustup/cargo) not found. Install from https://rustup.rs/ (with Visual Studio C++ Build Tools), reopen the terminal, and re-run." -ForegroundColor Yellow
        exit 1
    }
    if (Get-Command rustup -ErrorAction SilentlyContinue) {
        $Toolchain = (Select-String -Path (Join-Path $DesktopDir "rust-toolchain.toml") -Pattern 'channel\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
        if ($Toolchain) {
            Write-Host "[1/5] Ensuring Rust $Toolchain toolchain (per rust-toolchain.toml)..."
            rustup toolchain install $Toolchain
            if ($LASTEXITCODE -ne 0) { throw "rustup toolchain install $Toolchain failed with exit code $LASTEXITCODE" }
        }
    }

    Write-Host "[2/5] Compiling $ExeStem.exe (release-quick, --locked)..."
    Push-Location $DesktopDir
    try {
        $env:ARCNAVE_PRODUCT_ID = $ProductId
        $env:ARCNAVE_APP_NAME = $ProductName
        $env:OPENCODE_RUNE_WINDOW_TITLE = $ProductName
        $env:OPENCODE_RUNE_BUILD_CHANNEL = "stable"
        $env:OPENCODE_RUNE_VERSION = "$Version"
        $env:OPENCODE_VERSION = "$Version"
        cargo build -p opencode-desktop --bin opencode-desktop --profile release-quick --locked
        if ($LASTEXITCODE -ne 0) { throw "cargo build failed with exit code $LASTEXITCODE" }
    } finally {
        Pop-Location
    }
    $BuiltExe = Join-Path $DesktopDir "target\release-quick\opencode-desktop.exe"
    if ($env:CARGO_TARGET_DIR) { $BuiltExe = Join-Path $env:CARGO_TARGET_DIR "release-quick\opencode-desktop.exe" }
    if (-not (Test-Path $BuiltExe)) { throw "Build finished but the binary is missing: $BuiltExe" }
}

# 3. Stage the unified portable bundle (UI + Harness + ArcSand)
Write-Host "[3/5] Staging unified bundle in $StageDir ..."
if (Test-Path $StageDir) { Remove-Item -Recurse -Force $StageDir }
New-Item -ItemType Directory -Force -Path $StageDir | Out-Null
if (Test-Path $WorkDir) { Remove-Item -Recurse -Force $WorkDir }
New-Item -ItemType Directory -Force -Path $WorkDir | Out-Null

# 3a. Desktop UI binary, fonts, launchers, and licences
Copy-Item $BuiltExe (Join-Path $StageDir "$ExeStem.exe")
if (Test-Path (Join-Path $RepoRoot "ui\runtime\fonts")) {
    Copy-Item -Recurse (Join-Path $RepoRoot "ui\runtime\fonts") (Join-Path $StageDir "fonts")
}
foreach ($file in @("Start-ArcNave-GCloud.bat", "Start-ArcNave-LAN.bat", "Launch-ArcNave.bat", "README.txt", "arcnave-gcloud.env.example", "arcnave-lan.env.example")) {
    Copy-Item (Join-Path $PSScriptRoot $file) $StageDir
}
Copy-Item (Join-Path $RepoRoot "LICENSE") (Join-Path $StageDir "LICENSE.txt")
Copy-Item (Join-Path $DesktopDir "apps\desktop\assets\arcnave\icon.ico") (Join-Path $StageDir "$ExeStem.ico")
Copy-Item (Join-Path $DesktopDir "LICENSE") (Join-Path $StageDir "LICENSE-OpenCode.txt")
Copy-Item (Join-Path $DesktopDir "THIRD_PARTY_NOTICES.md") $StageDir
Copy-Item (Join-Path $RepoRoot "ui\LICENSE-Lucide.txt") $StageDir

# 3b. Cyber-Arc Harness.
# The desktop app points the runtime at {app}\harness\config (OPENCODE_CONFIG_DIR), and the runtime
# loads plugins\ and skills\ from that folder, so both are placed inside config\ in the bundle.
if (-not (Test-Path (Join-Path $HarnessDir "config\opencode.jsonc"))) { throw "Missing harness directory: $HarnessDir" }
$HarnessStage = Join-Path $StageDir "harness"
Copy-Item -Recurse $HarnessDir $HarnessStage
$DevOnly = Join-Path $HarnessStage "tests"
if (Test-Path $DevOnly) { Remove-Item -Recurse -Force $DevOnly }
foreach ($part in @("plugins", "skills")) {
    $from = Join-Path $HarnessStage $part
    if (-not (Test-Path $from)) { throw "Harness is missing ${part}: $from" }
    Move-Item $from (Join-Path (Join-Path $HarnessStage "config") $part)
}
if (-not (Test-Path (Join-Path $HarnessStage "config\plugins\session-sandbox\index.ts"))) { throw "Bundled harness is missing the session-sandbox plugin" }
if (-not (Test-Path (Join-Path $HarnessStage "config\plugins\session-sandbox\arcsand.ts"))) { throw "Bundled harness is missing the ArcSand sandbox backend" }
Write-Host "  [+] Bundled harness -> harness\ (config, plugins and skills under harness\config\)" -ForegroundColor Green

# 3c. ArcSand isolated sandbox platform (separate repository, pinned tag)
if (-not $SkipSandbox) {
    if (-not $ArcSandDir) {
        if ($ArcSandRef -notmatch '^(v\d+\.\d+\.\d+|[0-9a-f]{40})$') {
            throw "ArcSandRef must be a release tag (vX.Y.Z) or a full commit SHA, got '$ArcSandRef'. Use -ArcSandDir for a local checkout."
        }
        $ArcSandDir = Join-Path $DistDir "arcsand"
        if (Test-Path $ArcSandDir) { Remove-Item -Recurse -Force $ArcSandDir }
        $ArcSandOrigin = "$ArcSandRepo @ $ArcSandRef"
        Write-Host "  [+] Fetching ArcSand $ArcSandRef from $ArcSandRepo ..."
        if ($ArcSandRef -match '^v') {
            git clone --depth 1 --branch $ArcSandRef $ArcSandRepo $ArcSandDir
            if ($LASTEXITCODE -ne 0) { throw "Failed to clone ArcSand $ArcSandRef from $ArcSandRepo" }
        } else {
            git clone $ArcSandRepo $ArcSandDir
            if ($LASTEXITCODE -ne 0) { throw "Failed to clone ArcSand from $ArcSandRepo" }
            git -C $ArcSandDir checkout --detach $ArcSandRef
            if ($LASTEXITCODE -ne 0) { throw "Failed to check out ArcSand commit $ArcSandRef" }
        }
    } else {
        if (-not (Test-Path $ArcSandDir)) { throw "ArcSand directory not found: $ArcSandDir" }
        $ArcSandDir = (Resolve-Path $ArcSandDir).Path
        $ArcSandOrigin = "local checkout (-ArcSandDir)"
        Write-Host "  [+] Using local ArcSand checkout (-ArcSandDir): $ArcSandDir"
    }
    foreach ($required in @("installers\install-windows.ps1", "installers\install-windows.bat", "docker-compose.yml", "requirements.lock", "src")) {
        if (-not (Test-Path (Join-Path $ArcSandDir $required))) {
            throw "Invalid ArcSand directory (missing $required): $ArcSandDir"
        }
    }

    $SandboxStage = Join-Path $StageDir "sandbox"
    New-Item -ItemType Directory -Force -Path $SandboxStage | Out-Null
    $ArcSandItems = @(
        "src",
        "templates",
        "installers",
        "scripts",
        "docker-compose.yml",
        "docker-compose.offline.yml",
        "Dockerfile.api",
        "pyproject.toml",
        "requirements.lock",
        ".python-version",
        ".env.example",
        "LICENSE",
        "NOTICE",
        "THIRD-PARTY-LICENSES.md",
        "README.md"
    )
    foreach ($item in $ArcSandItems) {
        $src = Join-Path $ArcSandDir $item
        if (Test-Path $src) {
            Copy-Item -Recurse $src (Join-Path $SandboxStage $item)
        }
    }
    # Never ship build leftovers from a developer checkout.
    Get-ChildItem -Path $SandboxStage, $HarnessStage -Recurse -Force |
        Where-Object { $_.Name -eq '__pycache__' -or $_.Name -like '*.egg-info' -or $_.Name -eq '.pytest_cache' } |
        Sort-Object { $_.FullName.Length } -Descending |
        ForEach-Object { if (Test-Path -LiteralPath $_.FullName) { Remove-Item -LiteralPath $_.FullName -Recurse -Force } }
    # Tell the ArcSand installer which sandbox template image this product needs.
    Set-Content -Path (Join-Path $SandboxStage "install-templates.txt") -Value $SandboxTemplates -Encoding ascii
    $ArcSandCommit = "unknown"
    $ArcSandDescribe = "unknown"
    if (Test-Path (Join-Path $ArcSandDir ".git")) {
        $ArcSandCommit = (git -C $ArcSandDir rev-parse HEAD 2>$null | Out-String).Trim()
        $ArcSandDescribe = (git -C $ArcSandDir describe --tags --always --dirty 2>$null | Out-String).Trim()
    }
    Set-Content -Path (Join-Path $SandboxStage "ARCSAND-VERSION.txt") -Value @("source: $ArcSandOrigin", "commit: $ArcSandCommit", "describe: $ArcSandDescribe") -Encoding ascii
    Write-Host "  [+] Bundled ArcSand sandbox platform -> sandbox\ (template: $SandboxTemplates)" -ForegroundColor Green
} else {
    Write-Host "  [!] -SkipSandbox: the bundle has no sandbox\ folder, so commands will not be isolated by ArcSand." -ForegroundColor Yellow
}

# 4. Bundled runtime CLI: pinned version, verified SHA-256
Write-Host "[4/5] Bundling the OpenCode runtime CLI v$Version (SHA-256 pinned in cli-sha256.txt)..."
if ($CliZip) {
    if (-not (Test-Path $CliZip)) { throw "CLI archive not found: $CliZip" }
    $CliArchive = (Resolve-Path $CliZip).Path
} else {
    $CliArchive = Join-Path $WorkDir $CliAsset
    $CliUrl = "https://github.com/anomalyco/opencode/releases/download/v$Version/$CliAsset"
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri $CliUrl -OutFile $CliArchive -UseBasicParsing
}
$ActualCliHash = (Get-FileHash -Algorithm SHA256 $CliArchive).Hash.ToLowerInvariant()
if ($ActualCliHash -ne $ExpectedCliHash) {
    throw "SHA-256 mismatch for $CliAsset. Expected $ExpectedCliHash, got $ActualCliHash. Nothing was bundled."
}
Write-Host "  [+] SHA-256 verified: $ExpectedCliHash" -ForegroundColor Green
$CliExtract = Join-Path $WorkDir "cli"
Expand-Archive -Path $CliArchive -DestinationPath $CliExtract -Force
$CliBinary = Join-Path $CliExtract "opencode.exe"
if (-not (Test-Path $CliBinary)) { throw "$CliAsset does not contain opencode.exe" }
Copy-Item $CliBinary (Join-Path $StageDir "$ExeStem-CLI.exe")
# Read by the desktop app so it does not have to run the CLI just to learn its version.
Set-Content -Path (Join-Path $StageDir "opencode-cli.version") -Value $Version -Encoding ascii

# 5. Windows Setup .exe (Inno Setup 6) + portable ZIP
Write-Host "[5/5] Packaging installer & ZIP ..."
if (-not $SkipInstaller) {
    $compiler = Get-Command ISCC.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1
    if (!$compiler) { $compiler = Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Inno Setup 6\ISCC.exe' }
    if (!(Test-Path $compiler)) { throw 'Install Inno Setup 6 to produce the Windows installer (or pass -SkipInstaller)' }
    $spec = (Get-Content (Join-Path $PSScriptRoot $InnoScript) -Raw).Replace('@VERSION@', $Version)
    $spec = $spec.Replace('payload\', "$StageDir\").Replace('OutputDir=.', "OutputDir=$DistDir")
    $specPath = Join-Path $WorkDir "setup.iss"
    Set-Content -Path $specPath -Value $spec -Encoding utf8
    & $compiler $specPath
    if ($LASTEXITCODE) { throw 'Installer build failed' }
}

if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }
Compress-Archive -Path (Join-Path $StageDir "*") -DestinationPath $ZipPath -Force

Write-Host ""
Write-Host "DONE. Unified $ProductName Windows bundle ready (UI + Harness + ArcSand):" -ForegroundColor Green
Write-Host "  Folder : $StageDir"
Write-Host "  ZIP    : $ZipPath"
