; The Windows setup program that runs setup.ps1 for the user and lists HTPC Suite in Settings under Apps
; Build with ISCC.exe /DVersion=0.6.0 windows\installer.iss which writes dist\htpc-suite-setup.exe

#ifndef Version
  #define Version "0.0.0"
#endif

[Setup]
AppId={{6F1C2A4E-8B3D-4E7A-9C51-2D7E0B4A93F6}
AppName=HTPC Suite
AppVersion={#Version}
AppPublisher=HTPC Suite
AppPublisherURL=https://github.com/jsphgei-dot/htpc-suite
AppSupportURL=https://jsphgei-dot.github.io/htpc-suite/troubleshooting.html
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\HTPC Suite Setup
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
OutputDir=..\dist
OutputBaseFilename=htpc-suite-setup
UninstallDisplayName=HTPC Suite
UninstallDisplayIcon={sys}\shell32.dll,137
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible

[Files]
Source: "setup.ps1"; DestDir: "{app}"; Flags: ignoreversion

[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{localappdata}\htpc-suite\source\windows\install.ps1"" -Uninstall"; RunOnceId: "UninstallSuite"; Flags: waituntilterminated

[Code]
// Runs setup.ps1 once the files are in place and says so when it fails. A winget upgrade runs this too, so it updates the
// suite, and its silent run gets no message box to wait on
procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
begin
  if CurStep <> ssPostInstall then
    exit;
  WizardForm.StatusLabel.Caption := 'Installing HTPC Suite. This can take several minutes the first time.';
  if not Exec('powershell.exe', '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{app}\setup.ps1') + '"', '', SW_SHOW, ewWaitUntilTerminated, ResultCode) or (ResultCode <> 0) then
    SuppressibleMsgBox('HTPC Suite could not finish installing. The PowerShell window said why. Fix that, then run this setup again.', mbError, MB_OK, IDOK);
end;
