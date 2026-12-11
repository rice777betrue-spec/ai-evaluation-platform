# Offline DEV-004B contract, transport, scheduler, GEval and optional browser tests.
[CmdletBinding()]
param([string]$Browser=$env:AI_EVAL_BROWSER, [switch]$WithBrowser, [switch]$WithRegression)
$ErrorActionPreference='Stop'
if ($WithRegression -and !$WithBrowser) {throw 'Full regression includes browser tests; also supply -WithBrowser and -Browser.'}
$root=Split-Path -Parent $PSScriptRoot
$py=Join-Path $root '.venv/Scripts/python.exe'
$art=Join-Path $root 'artifacts/dev004b'
$judge=Join-Path $root 'artifacts/judge-env/Scripts/python.exe'
if (!(Test-Path -LiteralPath $py -PathType Leaf) -or !(Test-Path -LiteralPath $judge -PathType Leaf)) { throw 'Install the locked platform and separate local GEval Python environments first.' }
if (!(Get-Command openssl -ErrorAction SilentlyContinue)) { throw 'OpenSSL CLI required for temporary test-only mTLS certificates.' }
[void][IO.Directory]::CreateDirectory($art)
# Set these variables only for this run; never inherit a configured product or judge destination.
$isolated=@{AI_EVAL_XIYUE_BINDINGS=''; AI_EVAL_XIYUE_RUNTIME_IDS=''; AI_EVAL_JUDGE_AUTHORIZED='0'; AI_EVAL_JUDGE_ORIGINS=''; AI_EVAL_JUDGE_LAN_ORIGINS=''; AI_EVAL_JUDGE_PORT=''; AI_EVAL_JUDGE_MODEL=''; AI_EVAL_JUDGE_APPROVAL_FILE=''; AI_EVAL_JUDGE_PAIR_FILE=''; AI_EVAL_PUBLIC_MATERIAL_HASHES=''; AI_EVAL_ZHIPU_FIXED_PROBE='0'; AI_EVAL_FIXED_PROBE='0'; DEEPEVAL_TELEMETRY_OPT_OUT='1'; OTEL_SDK_DISABLED='true'; PYTHONUTF8='1'; PYTHONIOENCODING='utf-8'; AI_EVAL_DB=(Join-Path $art 'unopened-test.sqlite'); AI_EVAL_FRONTEND_DIST=(Join-Path $art 'dist'); AI_EVAL_BROWSER=''}
$isolated['AI_EVAL_PUBLIC_JUDGE_CATALOG']='[]'
$isolated['AI_EVAL_PROJECT_JUDGE_ONLY']='0' # baseline tests explicitly exercise the legacy loopback provider
foreach($name in 'GENERATOR_PROJECT','GENERATOR_MODEL','GENERATOR_PORT') {$isolated["AI_EVAL_$name"]=''}
$isolated['AI_EVAL_SCREENSHOTS']=Join-Path $art 'screens-a'
$isolated['AI_EVAL_B_SHOTS']=Join-Path $art 'screens-b'
$isolated['AI_EVAL_C_SHOTS']=Join-Path $art 'screens-c'
$prior=@{}
try {
    if ($WithBrowser) {
        if (!$Browser -or !(Test-Path -LiteralPath $Browser -PathType Leaf)) {throw 'Supply -Browser with a local Chromium executable path.'}
        if (!(Test-Path -LiteralPath (Join-Path $root 'frontend/node_modules') -PathType Container)){throw 'Install locked frontend dependencies first.'}
        # Never build over frontend/dist or point a browser at an existing service.
        Push-Location (Join-Path $root 'frontend'); try {
            & npm.cmd run build -- --outDir (Join-Path $art 'dist'); if ($LASTEXITCODE -ne 0) {throw 'Frontend build failed.'}
        } finally {Pop-Location}
        $isolated['AI_EVAL_BROWSER']=$Browser
    }
    foreach($key in $isolated.Keys){$prior[$key]=[Environment]::GetEnvironmentVariable($key,'Process');[Environment]::SetEnvironmentVariable($key,$isolated[$key],'Process')}
    Push-Location $root
    try {
        $suites=@('backend/tests/test_dev004b_contract.py','backend/tests/test_dev004b_adapter.py','backend/tests/test_dev004b_integration.py')
        if($WithBrowser){$suites+='backend/tests/test_dev004b_browser.py'}
        & $py -m pytest -q @suites --tb=short "--junitxml=$art/product-final.xml"
        if($LASTEXITCODE -ne 0){throw 'Offline tests failed; inspect the JUnit report.'}
        if ($WithRegression) {
            & $py -m pytest -q backend/tests '--ignore-glob=*test_dev004b_*.py' --tb=short "--junitxml=$art/regression-final.xml"
            if($LASTEXITCODE -ne 0){throw 'Existing regression tests failed; inspect the separate JUnit report.'}
        }
    } finally {Pop-Location}
} finally {foreach($key in $prior.Keys){[Environment]::SetEnvironmentVariable($key,$prior[$key],'Process')}}
