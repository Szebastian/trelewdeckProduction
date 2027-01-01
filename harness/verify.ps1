<#
.SYNOPSIS
    Gate único de verificación para Trelew Deck (Windows PowerShell).
.DESCRIPTION
    Ejecuta node --check, los tests JS (node --test), ruff, mypy y pytest de
    forma determinista y devuelve código de salida != 0 si falla algún paso.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File harness\verify.ps1
    powershell -ExecutionPolicy Bypass -File harness\verify.ps1 -Scope quick
    powershell -ExecutionPolicy Bypass -File harness\verify.ps1 -Targets "src\dj_automix\infrastructure\updater","tests\unit\test_updater.py"
#>
param(
    [ValidateSet("quick", "full")]
    [string]$Scope = "full",
    [string[]]$Targets = @()
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

$Python = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$Ruff   = Join-Path $RepoRoot ".venv\Scripts\ruff.exe"
$Mypy   = Join-Path $RepoRoot ".venv\Scripts\mypy.exe"

if (-not (Test-Path $Python)) {
    Write-Error "No se encontró el entorno virtual en $Python"
    exit 1
}

$Failed = @()

function Invoke-Gate {
    param([string]$Name, [scriptblock]$Command)
    Write-Host "`n=== [$Name] ===" -ForegroundColor Cyan
    & $Command
    if ($LASTEXITCODE -ne 0) {
        Write-Host "FAIL: $Name (exit $LASTEXITCODE)" -ForegroundColor Red
        $script:Failed += $Name
    } else {
        Write-Host "OK: $Name" -ForegroundColor Green
    }
}

# 1. Sintaxis JS frontend (si existe node)
$AppJs = Join-Path $RepoRoot "src\dj_automix\infrastructure\ui\web\app.js"
if ((Get-Command node -ErrorAction SilentlyContinue) -and (Test-Path $AppJs)) {
    Invoke-Gate "node --check" { node --check $AppJs }
}

# 1b. Tests de comportamiento del frontend (node:test)
$JsTests = @(Get-ChildItem -Path (Join-Path $RepoRoot "tests\unit") -Filter "*.js" -File -ErrorAction SilentlyContinue)
if ((Get-Command node -ErrorAction SilentlyContinue) -and $JsTests.Count -gt 0) {
    $JsArgs = @("--test") + @($JsTests | ForEach-Object { $_.FullName })
    Invoke-Gate "node --test (tests/unit/*.js)" { node @($JsArgs) }
}

$ParsedTargets = @()
foreach ($item in $Targets) {
    foreach ($part in ($item -split ",")) {
        $trimmed = $part.Trim()
        if ($trimmed) { $ParsedTargets += $trimmed }
    }
}

# 2. Ruff
if (Test-Path $Ruff) {
    $RuffArgs = if ($ParsedTargets.Count -gt 0) { @("check") + $ParsedTargets } else { @("check", "src", "tests") }
    Invoke-Gate "ruff" { & $Ruff @($RuffArgs) }
}

# 3. Mypy
if (Test-Path $Mypy) {
    # Nota: envolver en @() evita que PowerShell convierta el arreglo de un
    # solo elemento en un string (mypy recibiría "s","r","c" como rutas).
    $MypyArgs = if ($ParsedTargets.Count -gt 0) { @($ParsedTargets) } else { @("src") }
    Invoke-Gate "mypy" { & $Mypy @($MypyArgs) }
}

# 4. Pytest
$PytestArgs = if ($ParsedTargets.Count -gt 0) {
    $TestTargets = @($ParsedTargets | Where-Object { $_ -match "tests" })
    if ($TestTargets.Count -gt 0) { @("-m", "pytest", "-q") + $TestTargets } else { @("-m", "pytest", "-q", "tests\unit") }
} elseif ($Scope -eq "quick") {
    @("-m", "pytest", "-q", "tests\unit")
} else {
    @("-m", "pytest", "-q")
}
Invoke-Gate "pytest ($Scope)" { & $Python @($PytestArgs) }

Write-Host "`n=== RESUMEN ===" -ForegroundColor Cyan
if ($Failed.Count -gt 0) {
    Write-Host ("Fallaron: " + ($Failed -join ", ")) -ForegroundColor Red
    exit 1
}
Write-Host "Todos los checks pasaron." -ForegroundColor Green
exit 0
