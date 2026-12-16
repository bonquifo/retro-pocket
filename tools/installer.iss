; Retro Pocket's Windows installer (Inno Setup 6), built by tools/build_installers.py from the
; checked zip. Installs for the current user, so it needs no administrator rights and the app can
; go on updating itself.
#define App "Retro Pocket"
#define Python "{app}\python\pythonw.exe"
#define Script """{app}\app.py"""
#define Icon "{app}\frontend\ui\catalog\img\retro-pocket.ico"

[Setup]
AppId={{9D1B6C3E-5A57-4B8E-9C0B-7D1E2F4A6B10}
AppName={#App}
AppVersion={#Version}
AppPublisher=bonquifo
AppPublisherURL=https://bonquifo.github.io/retro-pocket/
DefaultDirName={localappdata}\Programs\Retro Pocket
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputBaseFilename=Retro-Pocket-Windows-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile={#Source}\frontend\ui\catalog\img\retro-pocket.ico
UninstallDisplayIcon={#Icon}

[Tasks]
Name: desktopicon; Description: "Add a shortcut to the desktop"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#App}"; Filename: "{#Python}"; Parameters: "{#Script}"; WorkingDir: "{app}"; IconFilename: "{#Icon}"
Name: "{autodesktop}\{#App}"; Filename: "{#Python}"; Parameters: "{#Script}"; WorkingDir: "{app}"; IconFilename: "{#Icon}"; Tasks: desktopicon
Name: "{autoprograms}\{#App} games folder"; Filename: "{app}\roms"

[Run]
Filename: "{#Python}"; Parameters: "{#Script}"; WorkingDir: "{app}"; Description: "Start Retro Pocket"; Flags: nowait postinstall skipifsilent

; Updates add and change files the installer never saw. Everything but the games folder goes.
[UninstallDelete]
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\emulators"
Type: filesandordirs; Name: "{app}\frontend"
Type: filesandordirs; Name: "{app}\__pycache__"
Type: files; Name: "{app}\*.py"
Type: files; Name: "{app}\*.json"
Type: files; Name: "{app}\*.md"
Type: files; Name: "{app}\Retro Pocket.cmd"
