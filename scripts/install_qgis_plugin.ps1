# Installs the Euphrates Flood Monitor plugin into a QGIS profile and checks that the engine can run.
# Close QGIS first. Usage:  .\scripts\install_qgis_plugin.ps1 [-Profile default] [-PluginsDir <folder>] [-SkipCheck]
# (or just double-click Install_Tool.bat in the project folder)
param([string]$Profile = "default", [string]$PluginsDir = "", [switch]$SkipCheck)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$src = Join-Path $root "qgis_plugin\euphrates_flood_monitor"
if (-not (Test-Path $src)) { throw "Plugin folder not found: $src. Run this from the unzipped tool folder." }

# --- 1. find QGIS and its Python
$qgis = Get-ChildItem "C:\Program Files" -Directory -Filter "QGIS 3.*" -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -First 1
if (-not $qgis) { throw "QGIS 3.x was not found under C:\Program Files. Install QGIS (3.34 or newer, 3.44 tested) first." }
$py = Get-ChildItem (Join-Path $qgis.FullName "apps") -Directory -Filter "Python3*" | Sort-Object Name -Descending | Select-Object -First 1
if (-not $py) { throw "The Python that comes with QGIS was not found in $($qgis.FullName)\apps." }
Write-Host "QGIS found: $($qgis.FullName)"

# --- 2. copy the plugin into the QGIS profile and record where the engine lives
$plugins = if ($PluginsDir) { $PluginsDir } else { Join-Path $env:APPDATA "QGIS\QGIS3\profiles\$Profile\python\plugins" }
if (-not (Test-Path $plugins)) { throw "QGIS profile plugin folder not found: $plugins. Start QGIS once and close it, then run this again (or pass -Profile)." }
$dst = Join-Path $plugins "euphrates_flood_monitor"
if (Test-Path $dst) { Remove-Item -Recurse -Force $dst }
Copy-Item -Recurse -Force $src $dst
Set-Content -Path (Join-Path $dst "engine_root.txt") -Value $root -Encoding UTF8
Write-Host "Plugin installed to: $dst"
Write-Host "Engine folder recorded as: $root"

# --- 2b. the extra Python packages (a release zip already has them in the deps folder; a plain source download does not)
if (-not (Test-Path (Join-Path $root "deps\pystac_client"))) {
  Write-Host "Installing the extra Python packages (needs internet)..."
  $req = Join-Path $root "requirements.txt"
  $oldEap = $ErrorActionPreference; $ErrorActionPreference = "Continue"      # pip writes warnings to stderr; they must not stop the installer
  & "$($py.FullName)\python.exe" -m pip install --quiet --target (Join-Path $root "deps") -r $req 2>&1 | Select-Object -Last 3 | ForEach-Object { Write-Host "  $_" }
  $ErrorActionPreference = $oldEap
  if (-not (Test-Path (Join-Path $root "deps\pystac_client"))) {
    Write-Host "Could not install them. Download RiverFlood_Tool_<date>.zip from the Releases page instead: it already contains them." -ForegroundColor Yellow
  }
}

# --- 3. check that the engine's Python packages load with QGIS's Python
if (-not $SkipCheck) {
  $q = $qgis.FullName
  $env:PATH = "$q\bin;$q\apps\qgis-ltr\bin;$($py.FullName);$($py.FullName)\Scripts;$env:PATH"
  $env:PYTHONHOME = $py.FullName; $env:PROJ_LIB = "$q\share\proj"; $env:PROJ_DATA = "$q\share\proj"
  $env:GDAL_DATA = "$q\apps\gdal\share\gdal"; $env:PYTHONPATH = "$root\deps;$root"
  $code = "from osgeo import gdal; import geopandas, shapely, scipy, pandas, numpy, openpyxl, matplotlib, pystac_client, planetary_computer; import engine.pipeline; print('engine imports OK (GDAL ' + gdal.__version__ + ')')"
  $out = & "$($py.FullName)\python.exe" -W ignore -c $code 2>&1
  if ($LASTEXITCODE -eq 0) { Write-Host ($out | Select-Object -Last 1) -ForegroundColor Green }
  else { Write-Host "WARNING: the engine check failed. Details:" -ForegroundColor Yellow; $out | Select-Object -Last 6 | ForEach-Object { Write-Host "  $_" } }
}
Write-Host ""
Write-Host "Next: start QGIS, Plugins > Manage and Install Plugins > Installed, tick 'Euphrates Flood Monitor'."
Write-Host "If it is not listed, open the Settings tab there and tick 'Show also experimental plugins'."
