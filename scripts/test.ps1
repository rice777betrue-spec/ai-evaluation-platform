param()
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
Set-Location $root
New-Item -ItemType Directory -Force logs | Out-Null
$env:PYTHONUTF8='1'; $env:PYTHONIOENCODING='utf-8'; $env:DEEPEVAL_TELEMETRY_OPT_OUT='1'
$env:AI_EVAL_JUDGE_AUTHORIZED='0'; $env:AI_EVAL_JUDGE_ORIGINS=''; $env:AI_EVAL_PUBLIC_MATERIAL_HASHES=''
$env:AI_EVAL_FIXED_PROBE='0'; $env:AI_EVAL_JUDGE_APPROVAL_FILE=''; $env:AI_EVAL_JUDGE_PAIR_FILE=''
$env:AI_EVAL_JUDGE_LAN_ORIGINS=''; $env:AI_EVAL_ZHIPU_FIXED_PROBE='0'
$env:AI_EVAL_FRONTEND_DIST=Join-Path $root 'frontend/dist'
if (!$env:AI_EVAL_BROWSER){$env:AI_EVAL_BROWSER='C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'}
$env:AI_EVAL_SCREENSHOTS="$root/artifacts/qa/screens-a"; $env:AI_EVAL_B_SHOTS="$root/artifacts/qa/screens-b"; $env:AI_EVAL_C_SHOTS="$root/artifacts/qa/screens-c"
& "$root/.venv/Scripts/python.exe" -m pytest -v -s @args *> "$root/logs/acceptance.log"
exit $LASTEXITCODE
