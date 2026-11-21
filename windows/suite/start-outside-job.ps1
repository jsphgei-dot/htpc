# Starts a program outside any job object the caller is in, through WMI's Win32_Process.Create, which a system
# service carries out. Steam puts everything a shortcut starts into one job and shows the shortcut as playing until that
# job is empty, so a tray app restarted by an update run from the Update HTPC Suite shortcut kept it playing for days
# (BUG-21). Start-Process can't leave the job, and Steam's job may not allow leaving it. Returns the new process id
function Start-OutsideJob([string]$CommandLine, [string]$Directory) {
    $result = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $CommandLine; CurrentDirectory = $Directory }
    if ($result.ReturnValue -ne 0) { throw "Windows could not start $CommandLine (Win32_Process.Create returned $($result.ReturnValue))" }
    return $result.ProcessId
}
