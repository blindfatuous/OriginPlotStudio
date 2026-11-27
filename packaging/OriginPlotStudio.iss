#ifndef AppVersion
  #error AppVersion is required
#endif
#ifndef AppFileVersion
  #error AppFileVersion is required
#endif
#ifndef Payload
  #error Payload is required
#endif
#ifndef InstallMarker
  #error InstallMarker is required
#endif
#ifndef OutputFolder
  #error OutputFolder is required
#endif

#ifdef SmokeTest
  #define ProductId "OriginPlotStudioPackagingSmoke"
  #define ProductName "Origin Plot Studio Packaging Smoke"
  #define FolderName "OriginPlotStudioPackagingSmoke"
#else
  #define ProductId "OriginPlotStudio"
  #define ProductName "Origin 绘图工作台"
  #define FolderName "OriginPlotStudio"
#endif

[Setup]
AppId={#ProductId}
AppName={#ProductName}
AppVersion={#AppVersion}
AppPublisher=Origin Plot Studio
VersionInfoVersion={#AppFileVersion}
VersionInfoTextVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\{#FolderName}
DefaultGroupName={#ProductName}
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
UninstallDisplayIcon={app}\OriginPlotStudio.exe
#ifdef SmokeTest
Uninstallable=no
#endif
SetupIconFile=..\assets\app.ico
WizardStyle=modern dynamic
Compression=lzma2/normal
SolidCompression=yes
CloseApplications=no
RestartApplications=no
OutputDir={#OutputFolder}
OutputBaseFilename=OriginPlotStudio-{#AppVersion}-x64

[Files]
Source: "{#Payload}"; DestDir: "{app}"; DestName: "OriginPlotStudio.exe"; Flags: ignoreversion
Source: "{#InstallMarker}"; DestDir: "{app}"; DestName: "installed.json"; Flags: ignoreversion

#ifndef SmokeTest
[Icons]
Name: "{userprograms}\Origin 绘图工作台"; Filename: "{app}\OriginPlotStudio.exe"; WorkingDir: "{app}"
Name: "{userdesktop}\Origin 绘图工作台"; Filename: "{app}\OriginPlotStudio.exe"; WorkingDir: "{app}"

[Run]
Filename: "{app}\OriginPlotStudio.exe"; WorkingDir: "{app}"; Description: "打开 Origin 绘图工作台"; Flags: nowait postinstall skipifsilent
#endif
