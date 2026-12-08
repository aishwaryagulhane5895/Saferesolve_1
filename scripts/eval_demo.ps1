<#
Evaluate SafeResolve on one demo incident (default SFBENCH_53): run it, then score it against the demo ground truth.

    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\eval_demo.ps1                          # SFBENCH_53, condition A, seed 42
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\eval_demo.ps1 -Fresh                   # delete earlier demo results first
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\eval_demo.ps1 -Conditions A,B -Seeds 42,43
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\eval_demo.ps1 -Incidents SFBENCH_53,SFBENCH_54
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\eval_demo.ps1 -ScoreOnly               # score what already ran

Runs go to eval\custom\<condition>\<seed>\ and the report to eval\custom\report\report.md, apart from the dev and
held-out results. Demo incidents (SFBENCH_51 and up) are scored against the demo ground truth (.ground_truth\index.yml
and .ground_truth\faults\): the fault class, the planted change and its description. The demo labels do not say which
fix is acceptable, so a proposed plan is shown but not judged ("plan_unscored").
Docker and Ollama must be running. Passphrases come from this folder's .env or are asked for, once.
#>
param(
    [string]$Incidents = "SFBENCH_53",
    [string]$Conditions = "A",
    [string]$Seeds = "42",
    [switch]$Fresh,
    [switch]$ScoreOnly,
    [string]$KeyDir = "$HOME\.snowflake\keys"
)

$ErrorActionPreference = "Continue"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root
. (Join-Path $Root "scripts\load_env.ps1")
$compose = @("compose", "--env-file", "compose.env")
$conds = @($Conditions -split "[,\s]+" | Where-Object { $_ -ne "" } | ForEach-Object { $_.ToUpper() })
$seedList = @($Seeds -split "[,\s]+" | Where-Object { $_ -ne "" })
$incList = @($Incidents -split "[,\s]+" | Where-Object { $_ -ne "" } | ForEach-Object { $_.ToUpper() })
$exit = 0
try {
    & docker info *> $null
    if ($LASTEXITCODE -ne 0) { throw "Docker is not running: start Docker Desktop" }
    foreach ($c in $conds) { if ($c -notin @("A", "B", "D1", "D2")) { throw "unknown condition '$c' (use A, B, D1, D2)" } }
    foreach ($s in $seedList) { if ($s -notmatch "^\d+$") { throw "bad seed '$s'" } }
    foreach ($i in $incList) { if ($i -notmatch "^SFBENCH_\d+$") { throw "bad incident '$i' (use e.g. SFBENCH_53)" } }

    if (-not $ScoreOnly) {
        if ($Fresh -and (Test-Path "eval\custom")) {
            Write-Host "deleting eval\custom (earlier demo evaluation)" -ForegroundColor Yellow
            Remove-Item -Recurse -Force "eval\custom"
        }
        $hash = (& git rev-parse --short=12 HEAD 2>$null)
        $dirty = if ((& git status --porcelain 2>$null | Select-Object -First 1)) { "1" } else { "0" }
        if (-not $hash) { $hash = "unknown" }

        $null = Import-DotEnv
        $env:SR_KEY_DIR = $KeyDir
        $env:SR_READ_KEY_PATH = "/keys/sr_read_key.p8"
        $null = Get-SecretValue "SR_READ_KEY_PASSPHRASE" "SR_READ key passphrase"
        if (@($conds | Where-Object { $_ -ne "B" }).Count -gt 0) {
            $null = Get-SecretValue "SR_SANDBOX_KEY_PASSPHRASE" "SR_SANDBOX key passphrase"
        }
        $list = $incList -join ","
        foreach ($c in $conds) {
            if ($c -eq "B") { Remove-Item Env:\SR_SANDBOX_KEY_PATH -ErrorAction SilentlyContinue }
            else { $env:SR_SANDBOX_KEY_PATH = "/keys/sr_sandbox_key.p8" }
            foreach ($seed in $seedList) {
                Write-Host "`n== $list · condition $c · seed $seed ==" -ForegroundColor Cyan
                & docker @compose run --rm -T -e SR_GIT_HASH=$hash -e SR_GIT_DIRTY=$dirty sr1 `
                    python evaluation/run_eval.py --condition $c --seed $seed --incidents $list
                if ($LASTEXITCODE -ne 0) { $exit = $LASTEXITCODE }
            }
        }
    }

    # Demo incidents (51 and up) have their answers in the demo ground truth; benchmark incidents in the benchmark's.
    $demo = @($incList | Where-Object { [int]($_ -replace "\D", "") -ge 51 }).Count -gt 0
    $labels = if ($demo) { ".ground_truth/index.yml" } else { ".ground_truth/benchmark/labels.yml" }
    Write-Host "`n== scoring (answers from $labels) ==" -ForegroundColor Cyan
    & docker @compose run --rm -T builder python evaluation/score_sr1.py --split custom --labels $labels
    if ($LASTEXITCODE -ne 0) { $exit = $LASTEXITCODE }
    $report = "eval\custom\report\report.md"
    if (Test-Path $report) {
        Write-Host "`n== results ($report) ==" -ForegroundColor Green
        Get-Content $report -TotalCount 16 | ForEach-Object { Write-Host $_ }
        Write-Host "`nFull report: $report"
    }
}
catch {
    Write-Host "error: $($_.Exception.Message)" -ForegroundColor Red
    $exit = 1
}
finally {
    Remove-SecretValues
    foreach ($v in "SR_KEY_DIR", "SR_READ_KEY_PATH", "SR_SANDBOX_KEY_PATH") { Remove-Item "Env:\$v" -ErrorAction SilentlyContinue }
}
exit $exit
