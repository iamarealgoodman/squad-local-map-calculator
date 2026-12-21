#define AppName "Squad 地图计算器"
#define AppVersion "1.3.8"
#define AppPublisher "iamarealgoodman"
#define AppURL "https://gitee.com/geng_shen_admin/squad-local-map-calculator"

[Setup]
AppId={{8E6B6D3A-6D7B-4B9E-9C61-5B2F0C5A7D11}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases
DefaultDirName={autopf}\SquadMapCalculator
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist
OutputBaseFilename=SquadMapCalculator-Setup-{#AppVersion}
SetupIconFile=app.ico
UninstallDisplayIcon={app}\SquadMapCalculator.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional tasks:"; Flags: checkedonce

[Files]
Source: "..\dist\SquadMapCalculator\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Squad 地图计算器"; Filename: "{app}\SquadMapCalculator.exe"
Name: "{group}\Uninstall Squad 地图计算器"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Squad 地图计算器"; Filename: "{app}\SquadMapCalculator.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\SquadMapCalculator.exe"; Description: "Launch Squad 地图计算器"; Flags: nowait postinstall skipifsilent
Filename: "{app}\SquadMapCalculator.exe"; Flags: nowait; Check: IsUpdateRelaunch

[Code]
function IsUpdateRelaunch(): Boolean;
begin
  Result := ExpandConstant('{param:RELAUNCH|0}') = '1';
end;
