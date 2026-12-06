<#
SafeResolve_1: run the tests, the model smoke test, or one live incident, in Docker (SafeResolve's image).

Usage (from E:\Aishwarya work\Saferesolve_1, PowerShell):
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run.ps1                       # offline tests
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run.ps1 -Smoke                # one call to each model
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run.ps1 -Incident SFBENCH_02  # one live incident
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run.ps1 -Shell

Key passphrases come from ..\SafeResolve\.env (SafeResolve's own loader) or are asked for, masked; they stay in this
PowerShell process, are passed to the container by name, and are cleared at the end. Ollama must be running.
#>
param(
    [switch]$Smoke,
    [switch]$Shell,
    [string]$Incident = "",
    [switch]$NoSandbox,
    [string]$KeyDir = "$HOME\.snowflake\keys"
)

$ErrorActionPreference = "Continue"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$SafeResolve = (Resolve-Path (Join-Path $Root "..\SafeResolve")).Path
Set-Location $Root
. (Join-Path $SafeResolve "scripts\load_env.ps1")
$exit = 1
try {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw "docker not found: start Docker Desktop" }
    & docker info *> $null
    if ($LASTEXITCODE -ne 0) { throw "Docker is not running: start Docker Desktop" }
    & docker image inspect saferesolve:dev *> $null
    if ($LASTEXITCODE -ne 0) { throw "image saferesolve:dev not found: build it in ..\SafeResolve (run_in_docker.ps1 -Build)" }
    $env:SR_KEY_DIR = $KeyDir
    foreach ($n in "SR_READ_KEY_PATH", "SR_SANDBOX_KEY_PATH") { Remove-Item "Env:\$n" -ErrorAction SilentlyContinue }

    if ($Incident) {
        $null = Import-DotEnv
        $env:SR_READ_KEY_PATH = "/keys/sr_read_key.p8"
        $null = Get-SecretValue "SR_READ_KEY_PASSPHRASE" "SR_READ key passphrase"
        if (-not $NoSandbox) {
            $env:SR_SANDBOX_KEY_PATH = "/keys/sr_sandbox_key.p8"
            $null = Get-SecretValue "SR_SANDBOX_KEY_PASSPHRASE" "SR_SANDBOX key passphrase"
            & docker compose run --rm sr1 python -m sr1 run-incident $Incident
        } else {
            & docker compose run --rm sr1 python -m sr1 run-incident $Incident --no-sandbox
        }
    } elseif ($Smoke) {
        & docker compose run --rm sr1 python scripts/smoke_models.py
    } elseif ($Shell) {
        & docker compose run --rm sr1 bash
    } else {
        & docker compose run --rm sr1 python -m pytest tests -q -p no:cacheprovider
    }
    $exit = $LASTEXITCODE
}
catch {
    Write-Host "error: $($_.Exception.Message)" -ForegroundColor Red
}
finally {
    Remove-SecretValues
    foreach ($n in "SR_KEY_DIR", "SR_READ_KEY_PATH", "SR_SANDBOX_KEY_PATH") {
        Remove-Item "Env:\$n" -ErrorAction SilentlyContinue
    }
}
exit $exit
