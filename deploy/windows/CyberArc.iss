; Cyber-Arc unified Windows installer (Inno Setup 6).
; Built by deploy\windows\Build-ArcNave-Desktop.ps1, which replaces @VERSION@ and the payload\ prefix.
;
; AppId is the upgrade/uninstall identity. It is unique per product so that ArcNave and Cyber-Arc
; install side by side and never overwrite or uninstall each other. Never change it for a
; released product.
;
; Shortcut flags: --tab-layout accepts "vertical" or "horizontal" (ui/packages/desktop/apps/desktop/src/app.rs);
; "vertical" is the intended Cyber-Arc default (session list in a side rail).
[Setup]
AppId=CyberArc.Desktop.Win64
AppName=Cyber-Arc
AppVersion=@VERSION@
AppVerName=Cyber-Arc @VERSION@
AppPublisher=ArcNave
AppPublisherURL=https://github.com/sabarisv15/cyber-arc
AppSupportURL=https://github.com/sabarisv15/cyber-arc/issues
AppUpdatesURL=https://github.com/sabarisv15/cyber-arc/releases
AppCopyright=Copyright (C) ArcNave contributors. Includes MIT-licensed OpenCode components.
VersionInfoVersion=@VERSION@.0
VersionInfoCompany=ArcNave
VersionInfoDescription=Cyber-Arc Setup
VersionInfoProductName=Cyber-Arc
VersionInfoProductVersion=@VERSION@
DefaultDirName={localappdata}\Programs\Cyber-Arc
DefaultGroupName=Cyber-Arc
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
LicenseFile=payload\LICENSE.txt
SetupIconFile=payload\CyberArc.ico
UninstallDisplayIcon={app}\CyberArc.exe
UninstallDisplayName=Cyber-Arc
OutputDir=.
OutputBaseFilename=Cyber-Arc-@VERSION@-Windows-x64-Setup
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
; Ask to close a running Cyber-Arc (and its bundled runtime) so files can be replaced on upgrade.
CloseApplications=yes
RestartApplications=no

[Files]
Source: "payload\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Cyber-Arc"; Filename: "{app}\CyberArc.exe"; Parameters: "--color-theme arcnave --scheme light --tab-layout vertical --ui-font ""Curious Sans"""; WorkingDir: "{app}"
Name: "{autodesktop}\Cyber-Arc"; Filename: "{app}\CyberArc.exe"; Parameters: "--color-theme arcnave --scheme light --tab-layout vertical --ui-font ""Curious Sans"""; WorkingDir: "{app}"
Name: "{group}\Cyber-Arc Sandbox Setup"; Filename: "{app}\sandbox\installers\install-windows.bat"; IconFilename: "{app}\CyberArc.ico"; WorkingDir: "{app}\sandbox"
Name: "{group}\Cyber-Arc Sandbox Stop"; Filename: "{app}\sandbox\installers\stop-windows.bat"; IconFilename: "{app}\CyberArc.ico"; WorkingDir: "{app}\sandbox"
Name: "{group}\Cyber-Arc LAN"; Filename: "{app}\Start-ArcNave-LAN.bat"; IconFilename: "{app}\CyberArc.ico"; WorkingDir: "{app}"
Name: "{group}\Cyber-Arc GCloud"; Filename: "{app}\Start-ArcNave-GCloud.bat"; IconFilename: "{app}\CyberArc.ico"; WorkingDir: "{app}"
Name: "{group}\Connection guide"; Filename: "{app}\README.txt"

[Run]
Filename: "{app}\sandbox\installers\install-windows.bat"; WorkingDir: "{app}\sandbox"; Description: "Set up the local ArcSand sandbox (requires Docker Desktop with WSL2)"; Flags: postinstall nowait skipifsilent unchecked
Filename: "{app}\CyberArc.exe"; Parameters: "--color-theme arcnave --scheme light --tab-layout vertical --ui-font ""Curious Sans"""; Description: "Open Cyber-Arc"; Flags: postinstall nowait skipifsilent unchecked

[UninstallRun]
; Stop and remove the ArcSand containers of this installation. Fails quietly when Docker is absent.
Filename: "{cmd}"; Parameters: "/c docker compose down"; WorkingDir: "{app}\sandbox"; Flags: runhidden; RunOnceId: "CyberArcStopArcSand"

[UninstallDelete]
; Files created after installation (sandbox .env with generated tokens, caches, local settings).
Type: filesandordirs; Name: "{app}\harness"
Type: filesandordirs; Name: "{app}\sandbox"
Type: filesandordirs; Name: "{app}\fonts"
Type: files; Name: "{app}\arcnave-lan.env"
Type: files; Name: "{app}\arcnave-gcloud.env"
Type: dirifempty; Name: "{app}"
