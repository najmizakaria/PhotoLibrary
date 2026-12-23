; Inno Setup 6 installer script for PhotoLibrary (Windows 10/11 x64)
; Build with: iscc packaging\PhotoLibrary.iss

#define MyAppName "PhotoLibrary"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "PhotoLibrary Local-First"
#define MyAppExeName "Launch-PhotoLibrary-Silent.vbs"

[Setup]
AppId={{7A4E0B5C-2F3C-4B27-9D1A-81D2B6E9A401}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
OutputDir=..\dist-release
OutputBaseFilename=PhotoLibrary-Setup-{#MyAppVersion}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\assets\photolibrary.ico

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\Launch-PhotoLibrary.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\Launch-PhotoLibrary.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\Launch-PhotoLibrary-Silent.vbs"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\Install-Desktop-Shortcut.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\assets\*"; DestDir: "{app}\assets"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\web\dist\*"; DestDir: "{app}\web\dist"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\engine\pyproject.toml"; DestDir: "{app}\engine"; Flags: ignoreversion
Source: "..\engine\photolibrary_engine\*"; DestDir: "{app}\engine\photolibrary_engine"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "__pycache__,*.pyc"

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\{#MyAppExeName}"""; WorkingDir: "{app}"; IconFilename: "{app}\assets\photolibrary.ico"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\{#MyAppExeName}"""; WorkingDir: "{app}"; IconFilename: "{app}\assets\photolibrary.ico"; Tasks: desktopicon

[Run]
Filename: "{sys}\wscript.exe"; Parameters: """{app}\{#MyAppExeName}"""; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

; NOTE: User catalog data (%LOCALAPPDATA%\PhotoLibrary) and user Originals folders are NEVER deleted on uninstall.
