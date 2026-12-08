<#
Saferesolve_1 (standalone): build a Snowflake demo incident (SFBENCH_51+) with host\make_sf_demo.py, in Docker.
Writes to Snowflake as SR_HARNESS_USER (SR_PROD, RUN_ARCHIVE / RUN_LOG, snapshot SR_BENCH_nn); about 8 min each.

Usage (from E:\Aishwarya work\Saferesolve_1, PowerShell):
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\build_demo.ps1 -List                 # no Snowflake
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\build_demo.ps1 -Status               # no Snowflake
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\build_demo.ps1 -Only SFBENCH_53
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\build_demo.ps1 -Rebuild SFBENCH_52

The harness key passphrase comes from this folder's .env (SR_HARNESS_KEY_PASSPHRASE) or is asked for, masked; it
stays in this PowerShell process, reaches the container by name only, and is cleared at the end.
Then resolve it:  scripts\run.ps1 -Incident SFBENCH_53
#>
param(
    [switch]$List,
    [switch]$Status,
    [string[]]$Only = @(),
    [string[]]$Rebuild = @(),
    [string]$KeyDir = "$HOME\.snowflake\keys"
)

$ErrorActionPreference = "Continue"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root
. (Join-Path $Root "scripts\load_env.ps1")
$exit = 1
$compose = @("compose", "--env-file", "compose.env")
try {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw "docker not found: start Docker Desktop" }
    & docker info *> $null
    if ($LASTEXITCODE -ne 0) { throw "Docker is not running: start Docker Desktop" }
    & docker image inspect saferesolve1:dev *> $null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "building image saferesolve1:dev from this folder (first time only, a few minutes)..."
        & docker @compose build sr1
        if ($LASTEXITCODE -ne 0) { throw "docker compose build failed" }
    }
    $env:SR_KEY_DIR = $KeyDir
    foreach ($n in "SR_READ_KEY_PATH", "SR_SANDBOX_KEY_PATH", "SR_HARNESS_KEY_PATH") { Remove-Item "Env:\$n" -ErrorAction SilentlyContinue }

    if ($List) {
        & docker @compose run --rm builder python host/make_sf_demo.py list
    } elseif ($Status) {
        & docker @compose run --rm builder python host/make_sf_demo.py status
    } else {
        $null = Import-DotEnv
        foreach ($n in "SR_READ_KEY_PATH", "SR_SANDBOX_KEY_PATH") { Remove-Item "Env:\$n" -ErrorAction SilentlyContinue }
        $env:SR_HARNESS_KEY_PATH = "/keys/sr_harness_key.p8"        # the key file as the container sees it
        if (-not (Test-Path (Join-Path $KeyDir "sr_harness_key.p8"))) { throw "no sr_harness_key.p8 in $KeyDir" }
        $null = Get-SecretValue "SR_HARNESS_KEY_PASSPHRASE" "SR_HARNESS key passphrase"
        # powershell -File passes "-Only A,B" as one string: split on commas and spaces
        $ids = @($Only | ForEach-Object { $_ -split '[,\s]+' } | Where-Object { $_ })
        $re = @($Rebuild | ForEach-Object { $_ -split '[,\s]+' } | Where-Object { $_ })
        $args2 = @("python", "host/make_sf_demo.py", "run")
        if ($ids) { $args2 += @("--only") + $ids }
        if ($re) { $args2 += @("--rebuild") + $re }
        & docker @compose run --rm builder @args2
    }
    $exit = $LASTEXITCODE
}
catch {
    Write-Host "error: $($_.Exception.Message)" -ForegroundColor Red
}
finally {
    Remove-SecretValues
    foreach ($n in "SR_KEY_DIR", "SR_READ_KEY_PATH", "SR_SANDBOX_KEY_PATH", "SR_HARNESS_KEY_PATH") {
        Remove-Item "Env:\$n" -ErrorAction SilentlyContinue
    }
}
exit $exit
