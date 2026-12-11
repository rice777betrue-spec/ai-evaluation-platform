$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$me = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$slot = @(Get-NetTCPConnection -State Listen | Where-Object LocalPort -eq 8126)
$ids = @($slot | ForEach-Object { [int]$_.OwningProcess })
$lab = Join-Path $env:LOCALAPPDATA 'AI-Eval-Lab\PRE-002B-20261209'
$members = @(foreach ($p in (Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'")) {
    $cmd = $p.CommandLine
    $known = $cmd -and (($cmd.Contains($lab) -and $cmd -match 'sealed_instance\.py["\s].*\bserve\s+8126\b') -or $cmd -match '(?:pb01_host|field_runtime)\.py["\s]+serve\b')
    if ($known) {
        $who = Invoke-CimMethod -InputObject $p -MethodName GetOwnerSid
        [ordered]@{pid=[int]$p.ProcessId; parent=[int]$p.ParentProcessId; born=$p.CreationDate.ToUniversalTime().ToString('o'); same_user=($who.ReturnValue -eq 0 -and $who.Sid -eq $me); exe=$p.ExecutablePath; cmd=$cmd}
    }
})
[ordered]@{listeners=@($slot | ForEach-Object { [ordered]@{address=$_.LocalAddress; pid=[int]$_.OwningProcess} }); processes=$members} | ConvertTo-Json -Depth 5 -Compress
