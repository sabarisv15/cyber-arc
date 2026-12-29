ArcNave Unified Bundle for Windows (x64)
========================================

Included inside your installation folder:
  - ArcNave.exe + ArcNave-CLI.exe  (Offline-first native Desktop UI)
  - harness\                       (Fixed Arc Harness: config, 14 skills, plugins)
  - sandbox\                       (ArcSand isolated sandbox runtime & installers)

Option A — Local Offline Sandbox (Recommended for standalone Windows PC):
1. Ensure Docker Desktop (WSL2 backend) is installed.
2. Run "ArcNave Sandbox Setup" from the Start Menu (or sandbox\installers\install-windows.bat).
3. Launch "ArcNave" from the Start Menu or Desktop shortcut.

Option B — Connect to On-Prem / Office LAN Linux GPU Server (no Docker needed locally):
1. Double-click:
     Start-ArcNave-LAN.bat
   (Supports either an auto-reconnecting OpenSSH tunnel or a direct HTTPS URL.
    Optional arcnave-lan.env file saves SSH_TARGET or ARCNAVE_SERVER_URL.)

Option C — Connect to GCloud GPU VM (on-demand):
1. Start your GCloud VM and run on the VM:
     bash ~/arcnave/deploy/gcloud/start-arcnave-vm.sh
2. Double-click:
     Start-ArcNave-GCloud.bat
   (Opens a keepalive IAP SSH tunnel with automatic 3-second reconnect,
    enables remote file uploads, and launches ArcNave.exe.)

Option D — Already have a local server on port 4096:
   Double-click:
     Launch-ArcNave.bat

Licenses: Includes MIT-licensed open-source components from OpenCode (LICENSE,
THIRD_PARTY_NOTICES.md) and Apache-2.0 components from ArcSand (sandbox\LICENSE).
