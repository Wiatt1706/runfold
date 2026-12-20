; Runfold — Commercial Inno Setup 6 Windows Installer Script
; Safe shortcut filenames (zero path-separator slashes!), custom brand wizard graphics,
; full PE version metadata, and %APPDATA%\AutoForgeStudio\data isolation across upgrades.

#ifndef MyAppVersion
  #define MyAppVersion "2.21.0"
#endif

#define MyAppName "Runfold"
#define MyAppPublisher "Runfold"
#define MyAppURL "https://runfold.top"
#define MyAppExeName "AutoForgeStudio.exe"

[Setup]
AppId={{8D7E4A6F-2C1B-49A1-9E3D-4F8B1C6A2E90}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} v{#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
AppCopyright=Copyright (c) 2026 Runfold. All rights reserved.
VersionInfoVersion={#MyAppVersion}.0
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppName} Setup Installer
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}
DefaultDirName={autopf}\Runfold
UsePreviousGroup=no
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist-release
OutputBaseFilename=Runfold-Setup-{#MyAppVersion}
SetupIconFile=autoforge.ico
WizardImageFile=wizard_banner.bmp
WizardSmallImageFile=wizard_small.bmp
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
CloseApplicationsFilter=AutoForgeStudio.exe,runfold-runo.exe
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式 (Create Desktop Shortcut)"; GroupDescription: "快捷方式选项:"
Name: "autostart"; Description: "开机托盘静默自启（推荐：保障重启后定时任务与远程网络自动恢复）"; GroupDescription: "启动选项:"

[Files]
Source: "..\dist\AutoForgeStudio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Comment: "使用浏览器打开 Runfold 工作台"
Name: "{group}\{#MyAppName} - Runo 悬浮助手"; Filename: "{app}\{#MyAppExeName}"; Parameters: "--desktop"; Comment: "打开 Runo 桌面悬浮助手"
Name: "{group}\{#MyAppName} - 管理员模式"; Filename: "{app}\{#MyAppExeName}"; Comment: "右键以管理员身份运行，支持高权限桌面与远程窗口操控"
Name: "{group}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "AutoForgeStudio"; ValueData: """{app}\{#MyAppExeName}"" --no-browser"; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "netsh"; Parameters: "advfirewall firewall add rule name=""Runfold LAN"" dir=in action=allow protocol=TCP localport=18765"; Flags: runhidden; Check: IsAdminInstallMode
Filename: "{app}\{#MyAppExeName}"; Description: "立即启动 {#MyAppName}"; Flags: nowait postinstall skipifsilent; Check: ShouldAutoLaunch
Filename: "{app}\{#MyAppExeName}"; Flags: nowait skipifnotsilent; Check: ShouldAutoLaunch

[Code]
function ShouldAutoLaunch: Boolean;
var
  I: Integer;
begin
  Result := True;
  for I := 1 to ParamCount do
  begin
    if CompareText(ParamStr(I), '/NOAUTOSTART') = 0 then
    begin
      Result := False;
      Exit;
    end;
  end;
end;
