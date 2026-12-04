<#
  FitGirl Downloader - one-command installer / updater

  Install or update (paste into PowerShell):
      irm https://raw.githubusercontent.com/ibru8171/fitgirl-downloader/main/install.ps1 | iex

  Uninstall:
      & ([scriptblock]::Create((irm https://raw.githubusercontent.com/ibru8171/fitgirl-downloader/main/install.ps1))) -Uninstall

  What it does:
    1. installs Python 3 (per-user, via winget) if it is missing
    2. installs 7-Zip (via winget) if it is missing
    3. downloads the latest FitGirl Downloader from GitHub into %LOCALAPPDATA%\FitGirlDownloader
    4. installs the Python package it needs (requests)
    5. adds Desktop + Start Menu shortcuts and "Send to > Extract and delete (FitGirl)"
    6. opens the app
#>
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'FitGirlDownloader'),
    [string]$Repo = 'ibru8171/fitgirl-downloader',
    [string]$Branch = 'main',
    [switch]$Uninstall,
    [switch]$NoShortcuts,
    [switch]$NoLaunch
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Ok($msg)   { Write-Host "    $msg" -ForegroundColor Green }
function Warn($msg) { Write-Host "    $msg" -ForegroundColor Yellow }

$AppName  = 'FitGirl Downloader'
$Desktop  = [Environment]::GetFolderPath('Desktop')
$Programs = [Environment]::GetFolderPath('Programs')
$SendTo   = [Environment]::GetFolderPath('SendTo')
$LnkDesktop = Join-Path $Desktop  "$AppName.lnk"
$LnkStart   = Join-Path $Programs "$AppName.lnk"
$LnkSendTo  = Join-Path $SendTo   'Extract and delete (FitGirl).lnk'

# ------------------------------------------------------------------ uninstall
if ($Uninstall) {
    Step "Uninstalling $AppName"
    foreach ($l in @($LnkDesktop, $LnkStart, $LnkSendTo)) {
        if (Test-Path $l) { Remove-Item $l -Force; Ok "removed $l" }
    }
    if (Test-Path $InstallDir) { Remove-Item $InstallDir -Recurse -Force; Ok "removed $InstallDir" }
    Warn "Your settings/queue in $env:APPDATA\FitGirlDL and your downloaded games were kept."
    Warn "Python and 7-Zip were left installed."
    return
}

Write-Host ""
Write-Host "  $AppName - installer" -ForegroundColor White
Write-Host "  download -> extract -> delete archives" -ForegroundColor DarkGray

# ------------------------------------------------------------------ helpers
function Get-PythonExe {
    $candidates = @(@('py', '-3'), @('python'))
    foreach ($c in $candidates) {
        if (-not (Get-Command $c[0] -ErrorAction SilentlyContinue)) { continue }
        $a = @()
        if ($c.Count -gt 1) { $a += $c[1] }
        $a += @('-c', 'import sys; print(sys.executable if sys.version_info >= (3, 9) else "")')
        try { $out = & $c[0] @a 2>$null } catch { continue }
        if ($LASTEXITCODE -eq 0 -and $out) {
            $exe = ($out | Select-Object -Last 1).Trim()
            if ($exe -and (Test-Path $exe)) { return $exe }
        }
    }
    $found = Get-ChildItem -Path "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe", "$env:ProgramFiles\Python3*\python.exe" -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending | Select-Object -First 1
    if ($found) { return $found.FullName }
    return $null
}

function Get-7Zip {
    foreach ($p in @("$env:ProgramFiles\7-Zip\7z.exe", "${env:ProgramFiles(x86)}\7-Zip\7z.exe")) {
        if ($p -and (Test-Path $p)) { return $p }
    }
    return $null
}

function Test-Winget { return [bool](Get-Command winget -ErrorAction SilentlyContinue) }

function New-Shortcut($Path, $Target, $Arguments, $WorkDir, $Icon, $Description) {
    $s = (New-Object -ComObject WScript.Shell).CreateShortcut($Path)
    $s.TargetPath = $Target
    $s.Arguments = $Arguments
    $s.WorkingDirectory = $WorkDir
    if ($Icon) { $s.IconLocation = $Icon }
    $s.Description = $Description
    $s.Save()
}

# ------------------------------------------------------------------ 1. Python
Step 'Checking Python'
$py = Get-PythonExe
if (-not $py) {
    if (-not (Test-Winget)) {
        throw 'Python 3 is not installed and winget is not available. Install Python from https://www.python.org/downloads/ (tick "Add python.exe to PATH") and run this command again.'
    }
    Warn 'Python not found - installing Python 3.12 (per-user)...'
    winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements | Out-Host
    $py = Get-PythonExe
    if (-not $py) { throw 'Python installation did not finish. Close this window, open a new PowerShell and run the command again.' }
}
Ok "Python: $py"
$pyw = Join-Path (Split-Path $py) 'pythonw.exe'
if (-not (Test-Path $pyw)) { $pyw = $py }

# ------------------------------------------------------------------ 2. 7-Zip
Step 'Checking 7-Zip'
$sevenZip = Get-7Zip
if (-not $sevenZip) {
    if (Test-Winget) {
        Warn '7-Zip not found - installing (Windows may ask for permission)...'
        try { winget install -e --id 7zip.7zip --silent --accept-package-agreements --accept-source-agreements | Out-Host } catch { }
        $sevenZip = Get-7Zip
    }
}
if ($sevenZip) { Ok "7-Zip: $sevenZip" } else { Warn 'Could not install 7-Zip automatically. Get it from https://www.7-zip.org/ (needed for extracting).' }

# ------------------------------------------------------------------ 3. download the app
Step "Downloading the latest version from github.com/$Repo"
$tmp = Join-Path $env:TEMP ('fitgirl-install-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmp | Out-Null
try {
    $zip = Join-Path $tmp 'repo.zip'
    Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/$Repo/archive/refs/heads/$Branch.zip" -OutFile $zip
    Expand-Archive -Path $zip -DestinationPath $tmp -Force
    $src = Get-ChildItem -Path $tmp -Directory | Select-Object -First 1
    if (-not (Test-Path (Join-Path $src.FullName 'tools\fitgirl_app.pyw'))) { throw 'Downloaded package looks incomplete.' }
    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
    Copy-Item -Path (Join-Path $src.FullName '*') -Destination $InstallDir -Recurse -Force
} finally {
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
Ok "Installed to $InstallDir"
$app = Join-Path $InstallDir 'tools\fitgirl_app.pyw'
$engine = Join-Path $InstallDir 'tools\fitgirl_autoextract.py'

# ------------------------------------------------------------------ 4. Python packages
Step 'Installing Python packages'
& $py -m pip --version *> $null
if ($LASTEXITCODE -ne 0) { & $py -m ensurepip --user *> $null }
& $py -m pip install --user --disable-pip-version-check -q -r (Join-Path $InstallDir 'tools\requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'pip could not install the required packages (check your internet connection).' }
Ok 'requests installed'

# ------------------------------------------------------------------ 5. shortcuts
if (-not $NoShortcuts) {
    Step 'Creating shortcuts'
    $icon = $null
    if ($sevenZip) { $fm = Join-Path (Split-Path $sevenZip) '7zFM.exe'; if (Test-Path $fm) { $icon = "$fm,0" } }
    $workDir = Join-Path $InstallDir 'tools'
    New-Shortcut $LnkDesktop $pyw "`"$app`"" $workDir $icon 'Download, extract and delete FitGirl repacks'
    Ok "Desktop:    $LnkDesktop"
    New-Shortcut $LnkStart $pyw "`"$app`"" $workDir $icon 'Download, extract and delete FitGirl repacks'
    Ok "Start Menu: $LnkStart"
    New-Shortcut $LnkSendTo $py "`"$engine`" --pause --files" $workDir $icon 'Extract the selected archives one by one, then permanently delete them'
    Ok "Send to:    Extract and delete (FitGirl)"
}

# ------------------------------------------------------------------ 6. launch
Write-Host ""
Write-Host "  Done! Open '$AppName' from your Desktop or Start Menu." -ForegroundColor Green
Write-Host "  Run the same command again any time to update." -ForegroundColor DarkGray
Write-Host ""
if (-not $NoLaunch) { Start-Process -FilePath $pyw -ArgumentList "`"$app`"" -WorkingDirectory (Join-Path $InstallDir 'tools') }
