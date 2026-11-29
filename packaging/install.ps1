<#
.SYNOPSIS
    Installe le binaire autonome `banc-cv.exe` sur un banc de test Windows (sans Python requis).
.EXAMPLE
    .\install.ps1
    .\install.ps1 -Flash
    .\install.ps1 -Flash -Port COM3
#>
param(
    [string]$InstallDir = "$env:LOCALAPPDATA\Programs\banc-cv",
    [switch]$Flash,
    [string]$Port = ""
)

$ErrorActionPreference = "Stop"
$BundleDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BinSrc = Join-Path $BundleDir "banc-cv.exe"

if (-not (Test-Path $BinSrc)) {
    Write-Error "Binaire introuvable : $BinSrc"
    exit 1
}

New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
$TargetBin = Join-Path $InstallDir "banc-cv.exe"
Copy-Item -Path $BinSrc -Destination $TargetBin -Force
Unblock-File -Path $TargetBin -ErrorAction SilentlyContinue

Write-Host "✔ Binaire installé : $TargetBin" -ForegroundColor Green

# Ajout au PATH utilisateur Windows si absent
$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (-not $UserPath) { $UserPath = "" }
$PathParts = $UserPath -split ";" | Where-Object { $_ -ne "" }
if ($PathParts -notcontains $InstallDir) {
    $NewPath = ($PathParts + $InstallDir) -join ";"
    [Environment]::SetEnvironmentVariable("Path", $NewPath, "User")
    $env:Path = "$env:Path;$InstallDir"
    Write-Host "✔ '$InstallDir' ajouté au PATH utilisateur Windows." -ForegroundColor Green
}

# Vérifie que le service Windows Smart Card (SCardSvr) tourne bien pour PC/SC
$ScService = Get-Service -Name "SCardSvr" -ErrorAction SilentlyContinue
if ($null -ne $ScService -and $ScService.Status -ne "Running") {
    Write-Host "⚠ Le service Windows 'Carte à puce' (SCardSvr) n'est pas démarré. Tentative de démarrage..." -ForegroundColor Yellow
    try {
        Start-Service -Name "SCardSvr"
        Write-Host "✔ Service SCardSvr démarré." -ForegroundColor Green
    } catch {
        Write-Host "  Lancez PowerShell en Administrateur et exécutez : Set-Service SCardSvr -StartupType Automatic; Start-Service SCardSvr" -ForegroundColor Yellow
    }
}

& $TargetBin --version

if ($Flash) {
    Write-Host "`n⚡ Flash du firmware Arduino..." -ForegroundColor Cyan
    if ($Port -ne "") {
        & $TargetBin flash-firmware --port $Port
    } else {
        & $TargetBin flash-firmware
    }
}

Write-Host "`n🩺 Vérification de l'état du banc :" -ForegroundColor Cyan
& $TargetBin status
Write-Host "`nProchaine étape sur un nouveau banc : lancez 'banc-cv calibrate --slot 1'" -ForegroundColor Yellow
