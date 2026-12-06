<#
SafeResolve_1 (standalone): run the tests, the model smoke test, or one live incident, in Docker (image
saferesolve1:dev, built from this folder on first use).

Usage (from E:\Aishwarya work\Saferesolve_1, PowerShell):
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run.ps1                       # offline tests
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run.ps1 -Smoke                # one call to each model
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run.ps1 -Incident SFBENCH_02  # one live incident
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run.ps1 -Shell

Key passphrases come from this folder's .env (scripts\load_env.ps1) or are asked for, masked; they stay in this
PowerShell process, are passed to the container by name, and are cleared at the end. Ollama must be running.
#>
param(
    [switch]$Smoke,
    [switch]$Shell,
    [string]$Incident = "",
    [switch]$NoSandbox,                       # skip the investigation's clone (no sandbox key loaded)
    [string]$KeyDir = "$HOME\.snowflake\keys"
)

$ErrorActionPreference = "Continue"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root
. (Join-Path $Root "scripts\load_env.ps1")          # standalone: this folder's loader and this folder's .env
$exit = 1
try {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw "docker not found: start Docker Desktop" }
    & docker info *> $null
    if ($LASTEXITCODE -ne 0) { throw "Docker is not running: start Docker Desktop" }
    & docker image inspect saferesolve1:dev *> $null
    if ($LASTEXITCODE -ne 0) {                         # standalone image, built from this folder's Dockerfile
        Write-Host "building image saferesolve1:dev from this folder (first time only, a few minutes)..."
        & docker compose --env-file compose.env build sr1
        if ($LASTEXITCODE -ne 0) { throw "docker compose build failed" }
    }
    $env:SR_KEY_DIR = $KeyDir
    foreach ($n in "SR_READ_KEY_PATH", "SR_SANDBOX_KEY_PATH") { Remove-Item "Env:\$n" -ErrorAction SilentlyContinue }

    # Compose reads compose.env (no secrets), never .env: the passphrases reach the container only from this
    # process, by name, and .env's Windows key paths can never replace the /keys/... paths set below.
    $compose = @("compose", "--env-file", "compose.env")
    if ($Incident) {
        # Passphrases come from this folder's .env (Import-DotEnv); Get-SecretValue asks only for one that is missing.
        $null = Import-DotEnv
        $env:SR_READ_KEY_PATH = "/keys/sr_read_key.p8"             # the key files as the container sees them
        $null = Get-SecretValue "SR_READ_KEY_PASSPHRASE" "SR_READ key passphrase"
        # The repair plan is never run. The sandbox key is loaded only for the investigation's own clone (read-only
        # checks); -NoSandbox skips it, and then only CODE faults can be confirmed (by the code diff).
        if (-not $NoSandbox) {
            $env:SR_SANDBOX_KEY_PATH = "/keys/sr_sandbox_key.p8"
            $null = Get-SecretValue "SR_SANDBOX_KEY_PASSPHRASE" "SR_SANDBOX key passphrase"
        } else {
            foreach ($n in "SR_SANDBOX_KEY_PATH", "SR_SANDBOX_KEY_PASSPHRASE") { Remove-Item "Env:\$n" -ErrorAction SilentlyContinue }
        }
        & docker @compose run --rm sr1 python -m saferesolve run-incident $Incident
    } elseif ($Smoke) {
        & docker @compose run --rm sr1 python scripts/smoke_models.py
    } elseif ($Shell) {
        & docker @compose run --rm sr1 bash
    } else {
        & docker @compose run --rm sr1 python -m pytest tests -q -p no:cacheprovider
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
