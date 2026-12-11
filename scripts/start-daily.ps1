[CmdletBinding()]
param([string]$FrontendDist='frontend/dist')
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$runtime=Join-Path $root 'artifacts/runtime-8112'
if(Get-NetTCPConnection -State Listen -LocalPort 8112 -ErrorAction SilentlyContinue){throw '8112 is occupied. Use normal shutdown first; never start another scheduler.'}
New-Item -ItemType Directory -Force -Path $runtime | Out-Null
$env:AI_EVAL_DB=Join-Path $runtime 'platform.sqlite'
$env:AI_EVAL_FRONTEND_DIST=Join-Path $root $FrontendDist
$env:AI_EVAL_BUILD='v0.9.5'
$env:PYTHONPATH=Join-Path $root 'backend'
$env:PYTHONUTF8='1'
$env:AI_EVAL_PROJECT_JUDGE_ONLY='1';$env:AI_EVAL_JUDGE_AUTHORIZED='0'
$env:AI_EVAL_JUDGE_APPROVAL_FILE=Join-Path $runtime 'approved-api-addresses.txt'
$env:AI_EVAL_JUDGE_PAIR_FILE=Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'AI Eval Platform\8112\address-confirmation.txt'
$env:AI_EVAL_JUDGE_ORIGINS='';$env:AI_EVAL_JUDGE_LAN_ORIGINS=''
$env:AI_EVAL_PUBLIC_JUDGE_CATALOG='[]';$env:AI_EVAL_PUBLIC_MATERIAL_HASHES=''
$env:AI_EVAL_FIXED_PROBE='1';$env:AI_EVAL_ZHIPU_FIXED_PROBE='0'
$env:AI_EVAL_XIYUE_BINDINGS='' # web connections; legacy test windows are never enabled here
$env:AI_EVAL_XIYUE_RUNTIME_IDS='librkllmrt.so'
$env:DEEPEVAL_TELEMETRY_OPT_OUT='1';$env:OTEL_SDK_DISABLED='true'
$python=Join-Path $root '.venv/Scripts/python.exe'
if(!(Test-Path (Join-Path $env:AI_EVAL_FRONTEND_DIST 'index.html'))){throw 'Build normal daily frontend first.'}
Push-Location $root
try {
 & $python -m alembic upgrade head
 if($LASTEXITCODE -ne 0){throw 'Migration failed; service not started.'}
 $stamp=Get-Date -Format 'yyyyMMdd-HHmmss'
 $p=Start-Process -WindowStyle Hidden -FilePath $python -WorkingDirectory $root -ArgumentList 'scripts/daily_host.py' -RedirectStandardOutput "$runtime\daily-$stamp.out.log" -RedirectStandardError "$runtime\daily-$stamp.err.log" -PassThru
 for($i=0;$i -lt 40;$i++){
  if($p.HasExited){throw "Service exited; inspect daily-$stamp.err.log"}
  try{$health=Invoke-RestMethod http://127.0.0.1:8112/api/v1/health -TimeoutSec 1}catch{$health=$null}
  if($health){Write-Output 'Daily platform ready: http://127.0.0.1:8112/#overview';return}
  Start-Sleep -Milliseconds 500
 }
 throw 'Startup not confirmed; inspect logs, do not launch a second process.'
}finally{Pop-Location}
