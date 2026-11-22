; Inno Setup script: wraps dist\PDF Reader into one Setup.exe.  Built by tools/build_windows.py.
; Installs for the current user only (no admin prompt).

#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#define AppName "PDF Reader"
#define AppExe "PDF Reader.exe"

[Setup]
AppId={{6C1C8E0B-2D4B-4D7A-9E2F-5C1A9B7E4F21}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=PDF Reader
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=PDFReader-Setup-{#AppVersion}
SetupIconFile=..\app\resources\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
ChangesAssociations=yes

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "pdfassoc"; Description: "Add PDF Reader to ""Open with"" for PDF files"; GroupDescription: "Files:"; Flags: unchecked

[Files]
Source: "..\dist\PDF Reader\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Classes\PDFReader.Document"; ValueType: string; ValueData: "PDF document"; Flags: uninsdeletekey; Tasks: pdfassoc
Root: HKCU; Subkey: "Software\Classes\PDFReader.Document\DefaultIcon"; ValueType: string; ValueData: """{app}\{#AppExe}"",0"; Tasks: pdfassoc
Root: HKCU; Subkey: "Software\Classes\PDFReader.Document\shell\open\command"; ValueType: string; ValueData: """{app}\{#AppExe}"" ""%1"""; Tasks: pdfassoc
Root: HKCU; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: string; ValueName: "PDFReader.Document"; ValueData: ""; Flags: uninsdeletevalue; Tasks: pdfassoc

[Run]
Filename: "{app}\{#AppExe}"; Description: "Start {#AppName}"; Flags: nowait postinstall skipifsilent
