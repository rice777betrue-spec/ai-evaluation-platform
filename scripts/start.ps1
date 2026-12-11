[CmdletBinding()]
param([ValidateRange(1024,65535)][int]$Port=8109, [string]$FrontendDist='frontend/dist', [switch]$EnableZhipu, [string[]]$ApprovedJudgeOrigins=@(), [string[]]$ApprovedLanOrigins=@(), [string[]]$ApprovedMaterialHashes=@())
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
# Keep the original 8109 path; alternate instances never share a worker database.
$runtime = if ($Port -eq 8109) { Join-Path $root 'artifacts/runtime' } else { Join-Path $root "artifacts/runtime-$Port" }
$python = Join-Path $root '.venv\Scripts\python.exe'
New-Item -ItemType Directory -Force $runtime | Out-Null
if ($Port -lt 1024) {throw 'Reserved service port.'}
if (Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object LocalPort -eq $port) { throw "Port $port already in use. No service was changed." }
$dist = [IO.Path]::GetFullPath((Join-Path $root $FrontendDist))
if (!(Test-Path -LiteralPath (Join-Path $dist 'index.html')) -or !(Test-Path -LiteralPath $python)) { throw 'Build the independent frontend and install backend requirements first (see README).' }
$env:AI_EVAL_FRONTEND_DIST = $dist
$env:AI_EVAL_DB = Join-Path $runtime 'platform.sqlite'
$env:PYTHONPATH = Join-Path $root 'backend'
$env:AI_EVAL_JUDGE_AUTHORIZED = '0'
$env:AI_EVAL_PROJECT_JUDGE_ONLY = '1'
$env:AI_EVAL_GENERATOR_PROJECT = ''
$env:AI_EVAL_PUBLIC_JUDGE_CATALOG = '[]'
# Approvals are local operator choices; never inferred from a browser form.
$env:AI_EVAL_JUDGE_APPROVAL_FILE = Join-Path $runtime 'approved-api-addresses.txt'
$env:AI_EVAL_JUDGE_PAIR_FILE = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) "AI Eval Platform\$Port\address-confirmation.txt"
if (!(Test-Path -LiteralPath $env:AI_EVAL_JUDGE_APPROVAL_FILE)) {
    [IO.File]::WriteAllText($env:AI_EVAL_JUDGE_APPROVAL_FILE, "# Trusted API base URLs only. One exact address per line. Never put API keys here.`r`n")
}
$env:AI_EVAL_JUDGE_ORIGINS = (@($ApprovedJudgeOrigins) + @(if ($EnableZhipu) { 'https://open.bigmodel.cn' })) -join ','
$env:AI_EVAL_JUDGE_LAN_ORIGINS = $ApprovedLanOrigins -join ','
$env:AI_EVAL_FIXED_PROBE = '1' # user-triggered, fixed text only; never a startup request
$env:AI_EVAL_ZHIPU_FIXED_PROBE = if ($EnableZhipu) { '1' } else { '0' }
$env:AI_EVAL_PUBLIC_MATERIAL_HASHES = $ApprovedMaterialHashes -join ','
$env:DEEPEVAL_TELEMETRY_OPT_OUT = '1'
$env:PYTHONUTF8 = '1'
Push-Location $root
try {
    & $python -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) {throw 'Isolated database migration failed.'}
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $p = Start-Process -WindowStyle Hidden -WorkingDirectory $root -FilePath $python -ArgumentList '-m','uvicorn','app.main:app','--host','127.0.0.1','--port',"$port",'--workers','1','--no-access-log' -RedirectStandardOutput "$runtime\$stamp.stdout.log" -RedirectStandardError "$runtime\$stamp.stderr.log" -PassThru
    for ($i=0;$i -lt 30;$i++) {
        if ($p.HasExited) {throw "Service exited; see $runtime\$stamp.stderr.log"}
        try {$health = Invoke-RestMethod "http://127.0.0.1:$port/api/v1/health" -TimeoutSec 1 -ErrorAction Stop} catch {$health=$null}
        if ($health) {Write-Output "AI Eval Platform ready: http://127.0.0.1:$port/#projects"; return}
        Start-Sleep -Milliseconds 500
    }
    throw "Health not confirmed; inspect $runtime\$stamp.stderr.log"
} finally {Pop-Location}

