; Inno Setup recipe: `iscc /DVersion=0.5.0 packaging\windows.iss` after PyInstaller.
[Setup]
AppId={{6D0B7C1E-6C0D-4C53-9B1B-3B1D6E2A7F54}
AppName=penpath
AppVersion={#Version}
AppPublisher=penpath
AppPublisherURL=https://github.com/sermelo/penpath
DefaultDirName={autopf}\penpath
DefaultGroupName=penpath
DisableProgramGroupPage=yes
; Just for this user, so no administrator password is asked.
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile=..\LICENSE
OutputDir=..\dist
OutputBaseFilename=penpath-{#Version}-windows-x64-setup
UninstallDisplayIcon={app}\penpath.exe
Compression=lzma2
SolidCompression=yes

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[InstallDelete]
; Files of the version before: a mix of two versions doesn't start.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\penpath\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\penpath"; Filename: "{app}\penpath.exe"
Name: "{autodesktop}\penpath"; Filename: "{app}\penpath.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\penpath.exe"; Description: "{cm:LaunchProgram,penpath}"; Flags: nowait postinstall skipifsilent
