; Monolith-Setup.exe: a normal Windows install wizard (Inno Setup). Installs for the current user only, so it never
; asks for admin rights; adds Monolith to the Start menu (and the desktop if ticked) and to Settings -> Apps for removal.
#define AppVersion GetEnv("MONOLITH_VERSION")
#if AppVersion == ""
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{8C1E5B2A-4F3D-4C6B-9A7E-2D5F1B3C9E01}
AppName=Monolith
AppVersion={#AppVersion}
AppVerName=Monolith {#AppVersion}
AppPublisher=Monolith
AppComments=Your phone's desktop on your PC
DefaultDirName={localappdata}\Programs\Monolith
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=.
OutputBaseFilename=Monolith-Setup
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\Monolith.exe
UninstallDisplayName=Monolith
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
; an open Monolith is closed before its files are replaced (updates just run the new installer)
CloseApplications=force

[Tasks]
Name: "desktopicon"; Description: "Put Monolith on the desktop"

[Files]
Source: "dist\Monolith\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
; the same file names the app's own "Shortcut on the Windows desktop" setting uses, so the two stay in step
Name: "{userprograms}\Monolith"; Filename: "{app}\Monolith.exe"; Comment: "Your phone's desktop on your PC"
Name: "{userdesktop}\Monolith"; Filename: "{app}\Monolith.exe"; Comment: "Your phone's desktop on your PC"; Tasks: desktopicon

[Run]
Filename: "{app}\Monolith.exe"; Description: "Open Monolith"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; shortcuts the app itself may have made later (desktop toggle, icon changes)
Type: files; Name: "{userdesktop}\Monolith.lnk"
Type: files; Name: "{userprograms}\Monolith.lnk"
