# 渲染期间阻止 Windows 睡眠（只挡空闲睡眠，不改系统设置）；渲染进程都退出后自己结束。
Add-Type -Namespace W -Name P -MemberDefinition '[System.Runtime.InteropServices.DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint f);'
while ($true) {
    [void][W.P]::SetThreadExecutionState(0x80000001)   # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
    Start-Sleep -Seconds 60
    $n = @(Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*render_film.py worker*' -or $_.CommandLine -like '*auto_assemble.py*' }).Count
    if ($n -eq 0) { break }
}
[void][W.P]::SetThreadExecutionState(0x80000000)
