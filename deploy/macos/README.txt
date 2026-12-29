Cyber-Arc for macOS (Apple Silicon)
===================================

1. Drag Cyber-Arc onto the Applications folder.
2. Double-click Install-ArcSand.command to set up the local sandbox
   (requires Docker Desktop or OrbStack). It copies the sandbox files to
     ~/Library/Application Support/Cyber-Arc/sandbox
   creates .env there with fresh random tokens, prepares the "cyber"
   sandbox image, and waits until http://127.0.0.1:8085 reports ready.
3. Open Cyber-Arc from Applications.

What is inside Cyber-Arc.app
  Contents/MacOS/CyberArc                desktop UI
  Contents/Resources/CyberArc-CLI        bundled runtime (OpenCode CLI)
  Contents/Resources/harness/          Cyber-Arc Harness: config, plugins, 19 skills
  Contents/Resources/sandbox/          ArcSand runtime (read-only copy)

Cyber-Arc starts the bundled runtime with the bundled harness automatically and
sends every shell command the assistant runs to ArcSand (http://127.0.0.1:8085),
so commands run inside a Docker container, never directly on your Mac. If ArcSand
is not running, commands are refused. Set ARCSAND_ALLOW_HOST_FALLBACK=1 to allow
unsandboxed commands on this Mac anyway.

The bundled config expects a model server:
  MUSE_BASE_URL (for example http://127.0.0.1:8080/v1) and MUSE_API_KEY
Apps started from Finder do not read your shell profile; set the variables with
  launchctl setenv NAME value
or start the app from Terminal:
  /Applications/Cyber-Arc.app/Contents/MacOS/CyberArc

First start: this build is ad-hoc signed and not notarized by Apple. macOS will
refuse to open it on first launch; right-click the app, choose Open, and confirm
(or allow it in System Settings - Privacy & Security). The same applies to
Install-ArcSand.command.

To stop the sandbox: run
  ~/Library/Application Support/Cyber-Arc/sandbox/installers/stop-mac.command
