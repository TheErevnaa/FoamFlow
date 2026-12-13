<#
.SYNOPSIS
  Installs and isolates OpenFOAM 13 WSL Runtime.
.DESCRIPTION
  This script creates an isolated WSL distro (OpenFOAM13Runtime), exports it from an existing Ubuntu distro,
  and verifies/installs OpenFOAM 13.
#>

param(
    # FF-H1473 / R11.7: <checkout>\.runtime\openfoam13 (git-ignored), the folder holding tools\openfoam13; any clone keeps it inside.
    [string]$RuntimeRoot = (Join-Path (Split-Path (Split-Path $PSScriptRoot)) ".runtime\openfoam13"),
    [string]$DistroName = "OpenFOAM13Runtime",
    [string]$UbuntuSource = "Ubuntu-22.04",
    [string]$UbuntuVersion = "22.04",
    [switch]$SkipInstall = $false,
    [switch]$ForceRecreate = $false,
    [switch]$NoParaview = $false
)

$ErrorActionPreference = "Stop"

Write-Host "=== Phase 1: Preflight Checks ==="
# Check WSL status
& wsl --status
if ($LASTEXITCODE -ne 0) {
    Write-Error "WSL is not installed or not running."
}

$distros = & wsl -l -v
Write-Host "Current WSL Distros:"
$distros | Out-String | Write-Host

# Parse if target distro exists
$distroExists = $false
foreach ($line in $distros) {
    if ($line -match "\b$DistroName\b") {
        $distroExists = $true
        break
    }
}

# An OpenFOAM another program looks after is never built beside, repaired or changed from here.
if ($env:FOAMFLOW_ENVIRONMENT_MANAGED_BY) {
    throw "FoamFlow's environment is looked after by $env:FOAMFLOW_ENVIRONMENT_MANAGED_BY (FOAMFLOW_ENVIRONMENT_MANAGED_BY). Nothing was changed. Repair it there, or run this script without that variable."
}
$machineNames = @(& wsl -l -q | ForEach-Object { ("$_" -replace "`0", "").Trim() } | Where-Object { $_ -and $_ -notmatch '^(docker-desktop|rancher-desktop|podman-)' })
foreach ($machineName in $machineNames) {
    & wsl -d $machineName -e test -f /etc/erevnaa-runtime.json
    if ($LASTEXITCODE -eq 0) {
        throw "The WSL machine $machineName is marked as looked after by another program (/etc/erevnaa-runtime.json). FoamFlow uses that machine, so no machine was built or changed. Repair it in the program that looks after it (Erevnaa.AI > Settings > Apps > Engineering environment)."
    }
}

# Create dedicated runtime root directories
Write-Host "Creating Runtime Directories under $RuntimeRoot..."
New-Item -ItemType Directory -Force "$RuntimeRoot\install" | Out-Null
New-Item -ItemType Directory -Force "$RuntimeRoot\wsl" | Out-Null
New-Item -ItemType Directory -Force "$RuntimeRoot\generated_cases" | Out-Null
New-Item -ItemType Directory -Force "$RuntimeRoot\artifacts" | Out-Null
New-Item -ItemType Directory -Force "$RuntimeRoot\logs" | Out-Null

$logFile = "$RuntimeRoot\logs\install.log"
Start-Transcript -Path $logFile -Append

try {
    if ($distroExists -and $ForceRecreate) {
        Write-Host "Unregistering existing distro $DistroName..."
        & wsl --unregister $DistroName
        $distroExists = $false
    }

    if (-not $distroExists -and -not $SkipInstall) {
        Write-Host "Cloning $UbuntuSource to create dedicated distro $DistroName..."
        $tarPath = "$RuntimeRoot\install\ubuntu-$UbuntuVersion-export.tar"
        $importPath = "$RuntimeRoot\wsl\$DistroName"
        
        Write-Host "Exporting $UbuntuSource to $tarPath..."
        & wsl --export $UbuntuSource $tarPath
        if ($LASTEXITCODE -ne 0) {
            Write-Error "Failed to export WSL distro $UbuntuSource."
        }

        Write-Host "Importing $DistroName to $importPath..."
        New-Item -ItemType Directory -Force $importPath | Out-Null
        & wsl --import $DistroName $importPath $tarPath --version 2
        if ($LASTEXITCODE -ne 0) {
            Write-Error "Failed to import WSL distro $DistroName."
        }
    }

    # Verify OpenFOAM 13 install inside the distro
    Write-Host "Checking for OpenFOAM 13 inside $DistroName..."
    $checkBashrc = & wsl -d $DistroName bash -c "test -f /opt/openfoam13/etc/bashrc && echo EXISTS || echo MISSING"
    $checkBashrc = $checkBashrc.Trim()

    if ($checkBashrc -eq "MISSING") {
        if ($SkipInstall) {
            Write-Error "OpenFOAM 13 bashrc is missing in $DistroName, but -SkipInstall was requested."
        }
        Write-Host "OpenFOAM 13 is missing. Installing OpenFOAM 13..."
        & wsl -d $DistroName bash -lc "sudo apt update"
        & wsl -d $DistroName bash -lc "sudo apt-add-repository -y universe && sudo apt update"
        & wsl -d $DistroName bash -lc "sudo apt install -y wget software-properties-common ca-certificates gnupg"
        & wsl -d $DistroName bash -lc "sudo sh -c 'wget -O - https://dl.openfoam.org/gpg.key > /etc/apt/trusted.gpg.d/openfoam.asc'"
        & wsl -d $DistroName bash -lc "sudo add-apt-repository -y http://dl.openfoam.org/ubuntu"
        & wsl -d $DistroName bash -lc "sudo apt update"
        & wsl -d $DistroName bash -lc "sudo apt -y install openfoam13"
    } else {
        Write-Host "OpenFOAM 13 is already installed in $DistroName."
    }

    # Verify/create non-root user 'foamuser'
    Write-Host "Verifying non-root user 'foamuser' inside $DistroName..."
    $checkUser = & wsl -d $DistroName bash -c "id -u foamuser 2>/dev/null || echo MISSING"
    $checkUser = $checkUser.Trim()
    if ($checkUser -eq "MISSING") {
        Write-Host "Creating non-root user 'foamuser'..."
        & wsl -d $DistroName useradd -m -s /bin/bash foamuser
        if ($LASTEXITCODE -ne 0) {
            Write-Error "Failed to create user foamuser inside $DistroName."
        }
    } else {
        Write-Host "User 'foamuser' already exists (UID $checkUser)."
    }

    # Ensure permissions for foamuser
    Write-Host "Ensuring permissions for 'foamuser'..."
    & wsl -d $DistroName chmod -R a+rX /opt/openfoam13

    # Verify running as foamuser
    Write-Host "Verifying OpenFOAM 13 runtime as foamuser..."
    $foamRunHelp = & wsl -d $DistroName -u foamuser bash -c "source /opt/openfoam13/etc/bashrc && foamRun -help"
    if ($foamRunHelp -match "Usage: foamRun") {
        Write-Host "foamRun: OK"
    } else {
        Write-Error "foamRun failed to execute properly."
    }

    $blockMeshHelp = & wsl -d $DistroName -u foamuser bash -c "source /opt/openfoam13/etc/bashrc && blockMesh -help"
    if ($blockMeshHelp -match "Usage: blockMesh") {
        Write-Host "blockMesh: OK"
    } else {
        Write-Error "blockMesh failed to execute properly."
    }

    # Generate environment.json
    $envJson = @"
{
  "wsl_distro": "$DistroName",
  "wsl_user": "foamuser",
  "wsl_version": 2,
  "ubuntu_version": "$UbuntuVersion",
  "openfoam_version": 13,
  "bashrc": "/opt/openfoam13/etc/bashrc",
  "install_path": "/opt/openfoam13"
}
"@
    $latestArtifactsDir = "$RuntimeRoot\artifacts\latest"
    New-Item -ItemType Directory -Force $latestArtifactsDir | Out-Null
    Set-Content -Path "$latestArtifactsDir\environment.json" -Value $envJson -Encoding utf8

    Stop-Transcript

    Write-Host ""
    Write-Host "========================================="
    Write-Host "OpenFOAM13Runtime status:"
    Write-Host "  WSL distro: $DistroName"
    Write-Host "  WSL version: 2"
    Write-Host "  Ubuntu: $UbuntuVersion"
    Write-Host "  OpenFOAM: 13"
    Write-Host "  bashrc: /opt/openfoam13/etc/bashrc"
    Write-Host "  foamRun: OK"
    Write-Host "  blockMesh: OK"
    Write-Host "========================================="
}
catch {
    Stop-Transcript
    Write-Error $_
    exit 1
}
