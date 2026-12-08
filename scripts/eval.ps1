<#
One command for the whole evaluation: run the conditions on a split, then score them.

    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\eval.ps1                  # dev: A, B, D1, D2 x 3 seeds, then score
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\eval.ps1 -Heldout         # the held-out set (the reported numbers)
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\eval.ps1 -ScoreOnly       # score what has already run
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\eval.ps1 -Fresh           # delete eval\dev first, then run and score

Options:
    -Heldout              use evaluation\heldout.txt instead of evaluation\dev.txt
    -Conditions A,B       which conditions (default A,B,D1,D2)
    -Seeds 42             which seeds (default 42,43,44)
    -ScoreOnly            skip the runs; only score
    -Fresh                delete this split's results first (the runs start from an empty memory)
    -CauseField name      the label field holding the fault description (find it with -Fields)
    -Fields               print the label file's field names (never values) and stop

Results: eval\<dev|heldout>\<condition>\<seed>\ for the runs and eval\<dev|heldout>\report\report.md for the scores.
Rerunning continues where it stopped. Passphrases come from this folder's .env or are asked for, once.
Docker and Ollama must be running.
#>
param(
    [switch]$Heldout,
    [string]$Conditions = "A,B,D1,D2",
    [string]$Seeds = "42,43,44",
    [switch]$ScoreOnly,
    [switch]$Fresh,
    [string]$CauseField = "",
    [switch]$Fields,
    [string]$KeyDir = "$HOME\.snowflake\keys"
)

$ErrorActionPreference = "Continue"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root
. (Join-Path $Root "scripts\load_env.ps1")
$split = if ($Heldout) { "heldout" } else { "dev" }
$compose = @("compose", "--env-file", "compose.env")
$conds = @($Conditions -split "[,\s]+" | Where-Object { $_ -ne "" } | ForEach-Object { $_.ToUpper() })
$seedList = @($Seeds -split "[,\s]+" | Where-Object { $_ -ne "" })
$exit = 0

function Invoke-Score {
    $a = @("evaluation/score_sr1.py", "--split", $split)
    if ($CauseField) { $a += @("--cause-field", $CauseField) }
    Write-Host "`n== scoring $split ==" -ForegroundColor Cyan
    & docker @compose run --rm -T builder python @a
    return $LASTEXITCODE
}

try {
    & docker info *> $null
    if ($LASTEXITCODE -ne 0) { throw "Docker is not running: start Docker Desktop" }

    if ($Fields) {
        & docker @compose run --rm -T builder python evaluation/score_sr1.py --fields
        exit $LASTEXITCODE
    }
    foreach ($c in $conds) { if ($c -notin @("A", "B", "D1", "D2")) { throw "unknown condition '$c' (use A, B, D1, D2)" } }
    foreach ($s in $seedList) { if ($s -notmatch "^\d+$") { throw "bad seed '$s' (use e.g. -Seeds 42,43,44)" } }

    if (-not $ScoreOnly) {
        if ($Fresh -and (Test-Path "eval\$split")) {
            Write-Host "deleting eval\$split (earlier $split results)" -ForegroundColor Yellow
            Remove-Item -Recurse -Force "eval\$split"
        }
        $hash = (& git rev-parse --short=12 HEAD 2>$null)
        $dirty = if ((& git status --porcelain 2>$null | Select-Object -First 1)) { "1" } else { "0" }
        if (-not $hash) { $hash = "unknown" }
        if ($dirty -eq "1") { Write-Host "note: uncommitted changes; rows record $hash+dirty" -ForegroundColor Yellow }

        # Keys, asked once for every condition: B needs only SR_READ; A, D1 and D2 also use the investigation's clone.
        $null = Import-DotEnv
        $env:SR_KEY_DIR = $KeyDir
        $env:SR_READ_KEY_PATH = "/keys/sr_read_key.p8"
        $null = Get-SecretValue "SR_READ_KEY_PASSPHRASE" "SR_READ key passphrase"
        $needClone = @($conds | Where-Object { $_ -ne "B" }).Count -gt 0
        if ($needClone) { $null = Get-SecretValue "SR_SANDBOX_KEY_PASSPHRASE" "SR_SANDBOX key passphrase" }

        $total = $conds.Count * $seedList.Count
        $n = 0
        Write-Host "evaluating $split · conditions $($conds -join ', ') · seeds $($seedList -join ', ') · $total run set(s)" -ForegroundColor Cyan
        foreach ($c in $conds) {
            # Condition B runs with no sandbox key, so no clone can be made.
            if ($c -eq "B") { Remove-Item Env:\SR_SANDBOX_KEY_PATH -ErrorAction SilentlyContinue }
            else { $env:SR_SANDBOX_KEY_PATH = "/keys/sr_sandbox_key.p8" }
            foreach ($seed in $seedList) {
                $n++
                Write-Host "`n== [$n/$total] condition $c · seed $seed ==" -ForegroundColor Cyan
                & docker @compose run --rm -T -e SR_GIT_HASH=$hash -e SR_GIT_DIRTY=$dirty sr1 `
                    python evaluation/run_eval.py --condition $c --seed $seed --split $split
                if ($LASTEXITCODE -eq 2) {
                    throw "a model could not be loaded (Ollama down or out of GPU memory). Fix Ollama, then rerun without -Fresh to resume"
                }
                if ($LASTEXITCODE -ne 0) { $exit = $LASTEXITCODE }
            }
        }
    }

    $code = Invoke-Score
    if ($code -ne 0) { $exit = $code }
    $report = "eval\$split\report\report.md"
    if (Test-Path $report) {
        Write-Host "`n== results ($report) ==" -ForegroundColor Green
        Get-Content $report -TotalCount 9 | ForEach-Object { Write-Host $_ }
        Write-Host "`nFull report: $report   ·   one line per run: eval\$split\report\outcomes.csv"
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
