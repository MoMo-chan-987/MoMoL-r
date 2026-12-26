; MoMoLauncher 安装脚本（Inno Setup 6）
; 编译：ISCC.exe installer\MoMoLauncher.iss
; 构建前先运行 packaging\build_windows.py 生成 dist\MoMoLauncher。

#define MyAppName "MoMoLauncher"
#define MyAppVersion "12261"
#define MyAppPublisher "MoMoLauncher"
#define MyAppExeName "MoMoLauncher.exe"

[Setup]
AppId={{ED9092F6-9E24-4291-ABDB-E53A0F73B0B2}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\release
OutputBaseFilename=MoMoLauncher-Setup-{#MyAppVersion}
SetupIconFile=..\assets\momo.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
LicenseFile=..\LICENSE
InfoBeforeFile=..\packaging\install-info.txt
AppMutex=Local\MoMoLauncher.SingleInstance
CloseApplications=no
UsePreviousAppDir=yes
SetupLogging=yes
VersionInfoVersion=12261.0.0.0
VersionInfoProductName={#MyAppName}
VersionInfoDescription={#MyAppName} Setup

[Languages]
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式(&D)"; GroupDescription: "附加图标："; Flags: checkedonce

[Files]
; 纵深防御：即使 dist 被误放了运行数据，也绝不随安装包分发（构建脚本另有硬检查）。
Source: "..\dist\MoMoLauncher\*"; DestDir: "{app}"; Excludes: "config.yaml,desktop-state.json,desktop-ipc.json,qrcode.png,data\*,logs\*,*.log,*.har,*.cookie,*.dmp,credentials*,ex_m\Release\config"; Flags: ignoreversion recursesubdirs createallsubdirs
; 升级时保留用户已有的 Ex_M 配置（gamepath/fpsvalue/ndither/hideuid）；全新安装才落默认的空白路径。
Source: "..\dist\MoMoLauncher\ex_m\Release\config"; DestDir: "{app}\ex_m\Release"; Flags: onlyifdoesntexist
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\docs\desktop.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\docs\privacy.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\docs\launch-policy.md"; DestDir: "{app}\docs"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Comment: "MoMoLauncher 桌面客户端"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Comment: "MoMoLauncher 桌面客户端"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "启动 {#MyAppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\data"
Type: filesandordirs; Name: "{app}\logs"
Type: files; Name: "{app}\config.yaml"
Type: files; Name: "{app}\desktop-state.json"
Type: files; Name: "{app}\desktop-ipc.json"
Type: filesandordirs; Name: "{app}\ex_m"
