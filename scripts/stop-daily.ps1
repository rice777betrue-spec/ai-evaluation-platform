[CmdletBinding()]
param()
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$runtime=Join-Path $root 'artifacts/runtime-8112'
$info=Get-Content -LiteralPath "$runtime\daily-instance.json" -Raw | ConvertFrom-Json
$listener=Get-NetTCPConnection -State Listen -LocalPort 8112 -ErrorAction SilentlyContinue
if(!$listener){Write-Output '8112 is already stopped.';return}
if(@($listener|Select-Object -ExpandProperty OwningProcess -Unique).Count -ne 1 -or $listener.OwningProcess -ne $info.pid){throw 'Listener identity changed; no shutdown request written.'}
$owner=Get-CimInstance Win32_Process -Filter "ProcessId = $($info.pid)"
if(!$owner.CommandLine.Contains('scripts/daily_host.py')){throw 'Not the daily host; no shutdown request written.'}
@{generation=$info.generation;action='graceful-stop'}|ConvertTo-Json -Compress|Set-Content -LiteralPath "$runtime\stop-request.json" -Encoding utf8NoBOM
for($i=0;$i -lt 120;$i++){
 if(!(Get-NetTCPConnection -State Listen -LocalPort 8112 -ErrorAction SilentlyContinue) -and (Test-Path "$runtime\stopped-$($info.generation).json")){Write-Output 'Normal shutdown completed. Database and worker closed.';return}
 Start-Sleep -Milliseconds 500
}
throw 'Graceful stop not confirmed. Do not force kill or start a second scheduler.'
