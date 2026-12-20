$ProgressPreference='SilentlyContinue'; $ErrorActionPreference='Stop'
# Sets up a test Sunshine and a portable test Azahar in %LOCALAPPDATA%\htpc-phone-test, apart from the owner's copies
# Needs sunshine-htpc-windows-x64.zip, azahar-htpc-windows-x64.zip and ctr.3dsx in that folder. Run it over SSH
$f="$env:LOCALAPPDATA\htpc-phone-test"; cd $f
if (!(Test-Path sun)) { Expand-Archive sunshine-htpc-windows-x64.zip sun }
if (!(Test-Path aza)) { Expand-Archive azahar-htpc-windows-x64.zip aza }
$sx = (Get-ChildItem sun -Recurse -Filter sunshine.exe | select -first 1).FullName
$ax = (Get-ChildItem aza -Recurse -Filter azahar.exe | select -first 1).FullName
"sunshine: $sx"; "azahar: $ax"
$u = Join-Path (Split-Path $ax) 'user'; New-Item -ItemType Directory -Force "$u\config","$u\sdmc" | Out-Null
@'
[Controls]
profile=0
profiles\size=1
profiles\1\name=default
profiles\1\motion_device\default=false
profiles\1\motion_device=engine:cemuhookudp
[Camera]
camera_inner_name\default=false
camera_inner_name=phone
camera_inner_config\default=false
camera_inner_config=front
camera_outer_left_name\default=false
camera_outer_left_name=phone
camera_outer_left_config\default=false
camera_outer_left_config=back
[Audio]
input_type\default=false
input_type=6
[UI]
confirmClose\default=false
confirmClose=false
'@ | Set-Content "$u\config\qt-config.ini" -Encoding ascii

$c="$f\sunconf"; New-Item -ItemType Directory -Force $c | Out-Null
$cs = $c -replace '\\','/'
@"
sunshine_name = htpc-phone-test
file_state = $cs/state.json
credentials_file = $cs/credentials.json
file_apps = $cs/apps.json
log_path = $cs/sunshine.log
pkey = $cs/key.pem
cert = $cs/cert.pem
controller = disabled
phone_motion_port = 26760
stream_audio = disabled
min_log_level = debug
"@ | Set-Content "$c\sunshine.conf" -Encoding ascii
'{"env":{},"apps":[{"name":"Desktop","image-path":"desktop.png"}]}' | Set-Content "$c\apps.json" -Encoding ascii
& $sx "$c\sunshine.conf" --creds htpctest htpctest-pass 2>&1 | select -last 2
if (!(Get-NetFirewallRule -DisplayName htpc-phone-test -ea 0)) { New-NetFirewallRule -DisplayName htpc-phone-test -Direction Inbound -Program $sx -Action Allow -Profile Private | Out-Null }
"firewall rule added"
"Set ws=CreateObject(""WScript.Shell""): ws.CurrentDirectory=""$(Split-Path $sx)"": ws.Run """"""$sx"""" """"$c\sunshine.conf"""""", 0, False" | Set-Content run-sun.vbs -Encoding ascii
"Set ws=CreateObject(""WScript.Shell""): ws.Run """"""$ax"""" """"$f\ctr.3dsx"""""", 7, False" | Set-Content run-aza.vbs -Encoding ascii
foreach ($n in 'sun','aza') {
  $a = New-ScheduledTaskAction -Execute wscript.exe -Argument "`"$f\run-$n.vbs`""
  $p = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive
  Register-ScheduledTask -TaskName "htpc-phone-test-$n" -Action $a -Principal $p -Force | Out-Null
}
"tasks ready"; Get-Content run-sun.vbs
$f="$env:LOCALAPPDATA\htpc-phone-test"
@'
$r="$env:LOCALAPPDATA\htpc-phone-test\close-result.txt"; Remove-Item $r -ea 0
$a = Get-Process -Id ([int](Get-Content "$env:LOCALAPPDATA\htpc-phone-test\close-pid.txt")) -ea 0
if (!$a -or $a.Path -notlike '*htpc-phone-test*') { "not the test azahar" | Set-Content $r; exit }
$t0=Get-Date; $sent=$a.CloseMainWindow()
if ($a.WaitForExit(20000)) { "closed in {0:n1} s, close sent $sent, exit {1}" -f ((Get-Date)-$t0).TotalSeconds, $a.ExitCode | Set-Content $r }
else { "HUNG: still open 20 s after close (sent $sent)" | Set-Content $r }
'@ | Set-Content "$f\close.ps1" -Encoding ascii
"Set ws=CreateObject(""WScript.Shell""): ws.Run ""powershell -NoProfile -ExecutionPolicy Bypass -File """"$f\close.ps1"""""", 0, False" | Set-Content "$f\close.vbs" -Encoding ascii
$act = New-ScheduledTaskAction -Execute wscript.exe -Argument "`"$f\close.vbs`""
Register-ScheduledTask -TaskName htpc-phone-test-close -Action $act -Principal (New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive) -Force | Out-Null
# Start-ScheduledTask htpc-phone-test-sun or -aza starts one on the desktop. To close the test Azahar, put its PID in
# close-pid.txt and start htpc-phone-test-close, which writes close-result.txt. SSH can't see desktop windows itself
