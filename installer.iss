#define AppName "MarkGrab"
#define AppVersion "1.3.2"

[Setup]
AppId={{B7C1E0A2-5D3F-4C8B-9A61-3D5E7F10A2C4}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=3SVerse
AppPublisherURL=https://3sverse.com
AppSupportURL=https://github.com/abaduchanna/MarkGrab
VersionInfoVersion={#AppVersion}
VersionInfoCompany=3SVerse
VersionInfoDescription={#AppName} Setup
VersionInfoProductName={#AppName}
DefaultDirName={autopf}\{#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=installer
OutputBaseFilename=MarkGrab_Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupIconFile=assets\markgrab.ico
UninstallDisplayIcon={app}\MarkGrab.exe
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"

[Files]
Source: "dist\MarkGrab\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "build_cache\bin\ffmpeg.exe"; DestDir: "{app}\bin"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\MarkGrab.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\MarkGrab.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\MarkGrab.exe"; Description: "Start MarkGrab"; Flags: nowait postinstall skipifsilent
