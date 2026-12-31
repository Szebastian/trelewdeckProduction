; Inno Setup script para Trelew Deck (instalador por usuario, sin privilegios admin)
; Nunca toca %LocalAppData%\TrelewDeck\data\ al instalar, actualizar o desinstalar.

#define MyAppName "Trelew Deck"
#define MyAppVersion "0.1.0"
#define MyAppPublisher "Trelew Deck Open Source"
#define MyAppURL "https://github.com/Szebastian/trelewdeckProduction"
#define MyAppExeName "TrelewDeck.exe"
#define MyAppDistDir "..\dist\TrelewDeck"

[Setup]
AppId={{8D4F6E2A-9B3C-4E7A-8A12-4F5B6C7D8E90}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\TrelewDeck
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
CloseApplications=yes
RestartApplications=no
OutputDir=..\dist\installer
OutputBaseFilename=TrelewDeck-Setup-{#MyAppVersion}
SetupIconFile=..\icon.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#MyAppExeName}
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#MyAppDistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[Code]
// Nota: No se declara [UninstallDelete] sobre {localappdata}\TrelewDeck\data\
// para preservar store.sqlite, profiles\, sessions\ y feedback\ del usuario.
