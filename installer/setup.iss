; Per-user installer for the folder build. build.bat passes the version:
;   iscc /DAppVersion=0.1.0 installer\setup.iss
#ifndef AppVersion
  #error Pass the version with /DAppVersion=x.y.z
#endif

[Setup]
AppId={{6F0B1C52-3C0E-4B57-9C39-5D1C9A8E7A41}
AppName=VideoEditor
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\VideoEditor
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\dist
OutputBaseFilename=VideoEditor-{#AppVersion}-setup
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\VideoEditor.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: desktopicon; Description: "Create a &desktop shortcut"; Flags: unchecked

[InstallDelete]
; Clear files from an older version before copying the new ones.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\VideoEditor\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\VideoEditor"; Filename: "{app}\VideoEditor.exe"
Name: "{autodesktop}\VideoEditor"; Filename: "{app}\VideoEditor.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\VideoEditor.exe"; Description: "Start VideoEditor"; Flags: nowait postinstall skipifsilent
