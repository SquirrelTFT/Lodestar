; Builds LodestarSetup.exe, the one file people download. It wraps the folder PyInstaller makes (build\dist\Lodestar).
;
;   iscc /DAppVersion=5.1 /DAppVersionNumeric=5.1.0.0 installer\lodestar.iss
;
; It installs for the current Windows user only, so there is no "allow this app to make changes" prompt, and it
; needs no other download. Saved history lives in the user's own folder (~\.deadlock-coach), outside the program folder,
; so installing a newer version or uninstalling never touches it unless the person says so.

#ifndef AppVersion
  #define AppVersion "0.0"
#endif
#ifndef AppVersionNumeric
  #define AppVersionNumeric "0.0.0.0"
#endif
#define AppName "Lodestar"
#define AppExe "Lodestar.exe"

[Setup]
; Keep this GUID. It is how Windows knows a new installer is an update of the same app.
AppId={{6E1B7A52-3C0D-4F5A-9B8E-2A4D7C91F0E3}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Lodestar
AppComments=A stats coach for Deadlock. Not affiliated with Valve.
DefaultDirName={autopf}\{#AppName}
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
PrivilegesRequired=lowest
OutputDir=..\build\installer
OutputBaseFilename=LodestarSetup
SetupIconFile=..\app\static\brand\lodestar.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no
VersionInfoVersion={#AppVersionNumeric}
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} setup

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Put a Lodestar icon on my desktop"; GroupDescription: "Shortcuts:"

[InstallDelete]
; Start from a clean program folder on every update, so no file from an older version is left behind.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\build\dist\Lodestar\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Open Lodestar"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; Lodestar stops when its window closes, but make sure no copy is still holding files before they are removed.
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM {#AppExe}"; Flags: runhidden; RunOnceId: "StopLodestar"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{%USERPROFILE}\.deadlock-coach');
    if (not UninstallSilent) and DirExists(DataDir) then
      if MsgBox('Also delete your saved Lodestar history (saved players, goals and notes)?' + #13#10 + #13#10 +
                'Choose No to keep it in case you install Lodestar again.',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(DataDir, True, True, True);
  end;
end;
