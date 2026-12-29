Cyber-Arc Unified Bundle for Windows (x64)
==========================================

Included in your installation folder:
  - CyberArc.exe          Offline-first native desktop UI
  - CyberArc-CLI.exe      Bundled runtime (OpenCode CLI, version in opencode-cli.version)
  - harness\              Cyber-Arc Harness: config, plugins and 19 skills (under harness\config\)
  - sandbox\              ArcSand isolated sandbox runtime and installers

How the parts are connected
---------------------------
CyberArc.exe starts CyberArc-CLI.exe as its local server and, because harness\ sits
next to it, passes these defaults (anything you set yourself wins):
  OPENCODE_CONFIG_DIR = <install folder>\harness\config
  OPENCODE_CONFIG     = <install folder>\harness\config\opencode.jsonc
  ARCNAVE_HARNESS_DIR = <install folder>\harness
  ARCSAND_URL         = http://127.0.0.1:8085   (only when sandbox\ is present)
With ARCSAND_URL set, every shell command the assistant runs is executed inside
an ArcSand Docker container, never directly on this PC. If ArcSand is not running,
commands are refused (they are NOT run unsandboxed). To allow unsandboxed
commands on this PC anyway, set ARCSAND_ALLOW_HOST_FALLBACK=1.

The bundled config expects a model server. Set these as Windows user environment
variables (Settings - System - About - Advanced system settings) before starting:
  MUSE_BASE_URL (for example http://127.0.0.1:8080/v1) and MUSE_API_KEY

Option A - Local sandbox on this PC (recommended for a standalone Windows PC)
1. Install Docker Desktop (WSL2 backend) and start it.
2. Run "Cyber-Arc Sandbox Setup" from the Start Menu
   (or sandbox\installers\install-windows.bat). It writes sandbox\.env, prepares
   the "cyber" sandbox image and waits until ArcSand reports ready.
3. Start "Cyber-Arc" from the Start Menu or the Desktop shortcut.

Option B - On-prem / office LAN Linux GPU server (no Docker needed locally)
1. Double-click Start-ArcNave-LAN.bat
   (auto-reconnecting OpenSSH tunnel or a direct HTTPS URL; optional settings
   file: copy arcnave-lan.env.example to arcnave-lan.env).

Option C - Google Cloud GPU VM (on demand)
1. Copy arcnave-gcloud.env.example to arcnave-gcloud.env and enter your own
   project ID, zone and VM name (nothing is built in; you are asked if missing).
2. Start your VM and run on the VM:
     bash ~/arcnave/deploy/gcloud/start-arcnave-vm.sh
3. Double-click Start-ArcNave-GCloud.bat
   (keepalive IAP SSH tunnel with automatic reconnect, remote file uploads).

Option D - A server is already listening on this PC
   Double-click Launch-ArcNave.bat

Ports
-----
All launchers and the Linux server script (harness\sandbox\run-server.sh) use
port 4096 by default. Override with the ARCNAVE_PORT environment variable
(OPENCODE_PORT is also accepted). ArcSand listens on 127.0.0.1:8085.

Shortcut options
----------------
The shortcuts start CyberArc.exe with:
  --color-theme arcnave --scheme light --tab-layout vertical --ui-font "Curious Sans"
--tab-layout accepts vertical (sessions in a side rail, the default here) or horizontal.

Uninstalling removes harness\, sandbox\ (including sandbox\.env) and fonts\.
Docker images and volumes created by ArcSand are kept; remove them in Docker Desktop.

Licenses: LICENSE.txt (Cyber-Arc), LICENSE-OpenCode.txt and THIRD_PARTY_NOTICES.md
(MIT-licensed OpenCode components), LICENSE-Lucide.txt, and sandbox\LICENSE
(Apache-2.0 ArcSand).
