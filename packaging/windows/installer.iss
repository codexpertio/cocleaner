; Installs for all users: the administrator helper must live where no normal program can change it.
[Setup]
AppId={{6C0F3B1E-5B0B-4A7B-9C33-1B0C3E0D7A51}
AppName=CoCleaner
AppVersion={#Version}
UninstallDisplayName=CoCleaner
AppPublisher=CoCleaner
AppPublisherURL=https://github.com/codexpertio/cocleaner
DefaultDirName={autopf}\CoCleaner
DisableProgramGroupPage=yes
DisableDirPage=yes
LicenseFile=..\..\LICENSE
UninstallDisplayIcon={app}\CoCleaner.exe
SetupIconFile=cocleaner.ico
OutputDir=..\..\dist
OutputBaseFilename=CoCleaner-Setup-{#Version}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
PrivilegesRequired=admin
CloseApplications=force
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\..\dist\CoCleaner\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\CoCleaner"; Filename: "{app}\CoCleaner.exe"; AppUserModelID: "CoCleaner"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueName: "CoCleaner memory alert"; Flags: dontcreatekey uninsdeletevalue

[Run]
Filename: "{app}\CoCleaner.exe"; Description: "Open CoCleaner"; Flags: postinstall nowait skipifsilent runasoriginaluser

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM CoCleaner.exe"; Flags: runhidden; RunOnceId: "stop"
