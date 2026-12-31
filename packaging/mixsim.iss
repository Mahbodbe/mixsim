; MixSim Phase 5.3: Inno Setup Windows Installer Script
#ifndef SourceDir
  #define SourceDir "..\build\dist\MixSim-win64"
#endif

[Setup]
AppName=MixSim
AppVersion=0.2.0
AppPublisher=MixSim
DefaultDirName={autopf}\MixSim
DefaultGroupName=MixSim
OutputDir=..\build\dist
OutputBaseFilename=MixSim-Setup-win64
Compression=lzma2
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=..\img\mixsim.ico

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\MixSim Schematic Editor"; Filename: "{app}\MixSim.bat"; IconFilename: "{app}\img\mixsim.ico"
Name: "{commondesktop}\MixSim"; Filename: "{app}\MixSim.bat"; IconFilename: "{app}\img\mixsim.ico"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional icons:"

[Run]
Filename: "{app}\MixSim.bat"; Description: "Launch MixSim"; Flags: postinstall nowait skipifsilent shellexec
