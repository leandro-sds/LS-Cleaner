#define MyAppName "LS Cleaner"
#define MyAppVersion "1.0.1"
#define MyAppPublisher "Leandro Souza"
#define MyAppExeName "LSCleaner.exe"

[Setup]
AppId={{9A4D7E21-3B6C-4F8A-A1D5-2E7C9B0F6D13}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\LS Cleaner
DefaultGroupName=LS Cleaner
DisableProgramGroupPage=yes
OutputDir=instalador
OutputBaseFilename=LS_Cleaner_Setup_{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "Criar atalho na Área de Trabalho"; GroupDescription: "Atalhos:"

[InstallDelete]
; restos da versao antiga feita com o PyInstaller
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\LSCleaner\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\LS Cleaner"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\Leia-me do LS Cleaner"; Filename: "{app}\LEIA-ME.txt"
Name: "{group}\Desinstalar LS Cleaner"; Filename: "{uninstallexe}"
Name: "{autodesktop}\LS Cleaner"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Abrir o LS Cleaner agora"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "schtasks.exe"; Parameters: "/Delete /F /TN ""LS Cleaner - limpeza automática"""; Flags: runhidden; RunOnceId: "RemoverAgendamento"

