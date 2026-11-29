<#
.SYNOPSIS
    Désinstalle complètement le binaire autonome `banc-cv.exe`, nettoie le PATH utilisateur et supprime `calibration.json`.
.EXAMPLE
    .\uninstall.ps1
    .\uninstall.ps1 -Yes
    .\uninstall.ps1 -DryRun
#>
param(
    [string]$InstallDir = $(if ($env:BANC_CV_INSTALL_DIR) { $env:BANC_CV_INSTALL_DIR } else { "$env:LOCALAPPDATA\Programs\banc-cv" }),
    [string]$CalibrationPath = $(if ($env:BANC_CV_CALIBRATION) { $env:BANC_CV_CALIBRATION } else { "" }),
    [switch]$Yes,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$ConfigDir = if ($env:APPDATA) { Join-Path $env:APPDATA "banc-cv" } else { Join-Path $HOME "AppData\Roaming\banc-cv" }
$TargetBin = Join-Path $InstallDir "banc-cv.exe"

$CalCandidates = @(
    (Join-Path $ConfigDir "calibration.json"),
    (Join-Path $InstallDir "calibration.json")
)
if ($CalibrationPath -ne "") {
    $CalCandidates += $CalibrationPath
}
if ($env:BANC_CV_BIN) {
    $CalCandidates += (Join-Path (Split-Path -Parent $env:BANC_CV_BIN) "calibration.json")
}
$CalCandidates = $CalCandidates | Select-Object -Unique

if (-not $Yes -and -not $DryRun) {
    Write-Host "⚠ Désinstallation complète de banc-cv :" -ForegroundColor Yellow
    Write-Host "  - Suppression du binaire : $TargetBin"
    Write-Host "  - Suppression systématique de calibration.json et du dossier : $ConfigDir"
    Write-Host "  - Retrait de '$InstallDir' du PATH utilisateur Windows"
    $Confirm = Read-Host "Confirmer la désinstallation ? [o/N]"
    if ($Confirm -notmatch '^(o|oui|y|yes)$') {
        Write-Host "Désinstallation annulée." -ForegroundColor Yellow
        exit 1
    }
}

$RemovedAny = $false

# 1. Suppression systématique des fichiers calibration.json
foreach ($CalFile in $CalCandidates) {
    if ($CalFile -and (Test-Path -LiteralPath $CalFile -PathType Leaf)) {
        if ($DryRun) {
            Write-Host "✔ [DryRun] Supprimerait la calibration : $CalFile" -ForegroundColor Cyan
        } else {
            Remove-Item -LiteralPath $CalFile -Force
            Write-Host "✔ Calibration supprimée : $CalFile" -ForegroundColor Green
        }
        $RemovedAny = $true
    }
}

# 2. Suppression du dossier de configuration %APPDATA%\banc-cv s'il est vide
if (Test-Path -LiteralPath $ConfigDir -PathType Container) {
    $Remaining = Get-ChildItem -LiteralPath $ConfigDir -Force -ErrorAction SilentlyContinue
    if ($DryRun) {
        Write-Host "✔ [DryRun] Nettoierait le dossier : $ConfigDir" -ForegroundColor Cyan
    } elseif (-not $Remaining -or $Remaining.Count -eq 0) {
        Remove-Item -LiteralPath $ConfigDir -Force -ErrorAction SilentlyContinue
        Write-Host "✔ Dossier nettoyé : $ConfigDir" -ForegroundColor Green
    }
}

# 3. Suppression du binaire banc-cv.exe et du dossier d'installation s'il est vide
$BinCandidates = @($TargetBin)
if ($env:BANC_CV_BIN) {
    $BinCandidates += $env:BANC_CV_BIN
}
$BinCandidates = $BinCandidates | Select-Object -Unique

foreach ($BinFile in $BinCandidates) {
    if ($BinFile -and (Test-Path -LiteralPath $BinFile -PathType Leaf)) {
        if ($DryRun) {
            Write-Host "✔ [DryRun] Supprimerait le binaire : $BinFile" -ForegroundColor Cyan
        } else {
            Remove-Item -LiteralPath $BinFile -Force
            Write-Host "✔ Binaire supprimé : $BinFile" -ForegroundColor Green
        }
        $RemovedAny = $true
    }
}

if (Test-Path -LiteralPath $InstallDir -PathType Container) {
    $RemainingInstall = Get-ChildItem -LiteralPath $InstallDir -Force -ErrorAction SilentlyContinue
    if (-not $DryRun -and (-not $RemainingInstall -or $RemainingInstall.Count -eq 0)) {
        Remove-Item -LiteralPath $InstallDir -Force -ErrorAction SilentlyContinue
        Write-Host "✔ Dossier d'installation supprimé : $InstallDir" -ForegroundColor Green
    }
}

# 4. Nettoyage du PATH utilisateur Windows
$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
if ($UserPath) {
    $NormTarget = $InstallDir.TrimEnd('\', '/')
    $PathParts = $UserPath -split ";" | Where-Object { $_ -ne "" }
    $FilteredParts = $PathParts | Where-Object { $_.Trim().TrimEnd('\', '/') -ine $NormTarget }
    if ($FilteredParts.Count -lt $PathParts.Count) {
        if ($DryRun) {
            Write-Host "✔ [DryRun] Retirerait '$InstallDir' du PATH utilisateur Windows." -ForegroundColor Cyan
        } else {
            $NewPath = $FilteredParts -join ";"
            [Environment]::SetEnvironmentVariable("Path", $NewPath, "User")
            $CurrentParts = $env:Path -split ";" | Where-Object { $_.Trim().TrimEnd('\', '/') -ine $NormTarget }
            $env:Path = $CurrentParts -join ";"
            Write-Host "✔ '$InstallDir' retiré du PATH utilisateur Windows." -ForegroundColor Green
        }
        $RemovedAny = $true
    }
}

if (-not $RemovedAny) {
    Write-Host "ℹ Aucun binaire installé ni fichier calibration.json détecté." -ForegroundColor Gray
} else {
    Write-Host "✔ Désinstallation terminée." -ForegroundColor Green
}
