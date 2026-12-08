<#
SafeResolve: load Snowflake settings and key passphrases from the project's .env file into THIS PowerShell process.

Dot-source it at the top of a script:
    . (Join-Path $PSScriptRoot "..\..\scripts\load_env.ps1")      # adjust the relative path
    Import-DotEnv                                               # loads <project root>\.env if it exists

Then ask for a value only when .env did not provide it:
    Get-SecretValue "SR_READ_KEY_PASSPHRASE" "SR_READ key passphrase"

Rules
* Only these names are loaded: SNOWFLAKE_ACCOUNT, PRIVATE_KEY_PASSPHRASE and SR_* (anything else is ignored).
* Values are set for this process only (never machine or user environment) and are NEVER printed;
  Import-DotEnv reports variable NAMES only.
* Empty values are skipped, so a passphrase left blank in .env is asked for instead.
* Lines: NAME=value, optional quotes ("..." or '...'), comments starting with #. No variable expansion.
* Remove-SecretValues clears every *PASSPHRASE variable at the end of a script.
#>

$script:SafeResolveRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$script:AllowedEnvName = '^(SNOWFLAKE_ACCOUNT|PRIVATE_KEY_PASSPHRASE|SR_[A-Z0-9_]+)$'

function Import-DotEnv {
    param([string]$Path = (Join-Path $script:SafeResolveRoot ".env"))
    $loaded = @()
    if (-not (Test-Path -LiteralPath $Path)) {
        Write-Host "no .env at ${Path}: values will be asked for" -ForegroundColor Yellow
        return $loaded
    }
    foreach ($raw in Get-Content -LiteralPath $Path -Encoding UTF8) {
        $line = $raw.Trim()
        if (-not $line -or $line.StartsWith("#")) { continue }
        $eq = $line.IndexOf("=")
        if ($eq -lt 1) { continue }
        $name = $line.Substring(0, $eq).Trim()
        $value = $line.Substring($eq + 1).Trim()
        if ($name -notmatch $script:AllowedEnvName) { continue }
        if ($value.Length -ge 2 -and (($value.StartsWith('"') -and $value.EndsWith('"')) -or
                                       ($value.StartsWith("'") -and $value.EndsWith("'")))) {
            $value = $value.Substring(1, $value.Length - 2)
        } elseif ($value -match '\s+#') {
            $value = ($value -split '\s+#', 2)[0].TrimEnd()          # inline comment after an unquoted value
        }
        if (-not $value) { continue }
        [Environment]::SetEnvironmentVariable($name, $value, "Process")
        $loaded += $name
    }
    $secrets = @($loaded | Where-Object { $_ -match 'PASSPHRASE' }).Count
    Write-Host ("loaded from .env: {0} setting(s), {1} passphrase(s) (values not shown)" -f ($loaded.Count - $secrets), $secrets) -ForegroundColor DarkGray
    return $loaded
}

function Get-SecretValue {
    # Returns the value of an environment variable; asks for it (masked) only when it is not set.
    param([Parameter(Mandatory)][string]$Name, [Parameter(Mandatory)][string]$Prompt)
    $current = [Environment]::GetEnvironmentVariable($Name, "Process")
    if (-not $current) {
        $current = [Net.NetworkCredential]::new('', (Read-Host $Prompt -AsSecureString)).Password
        [Environment]::SetEnvironmentVariable($Name, $current, "Process")
    }
    return $current
}

function Set-DefaultValue {
    # Sets an environment variable only when .env (or the caller) did not already set it.
    param([Parameter(Mandatory)][string]$Name, [Parameter(Mandatory)][string]$Value)
    if (-not [Environment]::GetEnvironmentVariable($Name, "Process")) {
        [Environment]::SetEnvironmentVariable($Name, $Value, "Process")
    }
}

function Remove-SecretValues {
    # Clears every passphrase from this process (call it in `finally`).
    Get-ChildItem Env: | Where-Object { $_.Name -match 'PASSPHRASE' } |
        ForEach-Object { Remove-Item "Env:$($_.Name)" -ErrorAction SilentlyContinue }
}
