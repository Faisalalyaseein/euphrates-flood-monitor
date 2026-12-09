# Runs a script with the QGIS-bundled Python (no separate Python install needed).
# Usage: .\run_qgis_python.ps1 scripts\phase4_run.py [args]     (finds the newest QGIS 3.x under C:\Program Files)
$qd = Get-ChildItem "C:\Program Files" -Directory -Filter "QGIS 3.*" -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -First 1
if (-not $qd) { throw "QGIS 3.x not found under C:\Program Files." }
$q = $qd.FullName
$py = (Get-ChildItem "$q\apps" -Directory -Filter "Python3*" | Sort-Object Name -Descending | Select-Object -First 1).FullName
$env:PATH = "$q\bin;$q\apps\qgis-ltr\bin;$q\apps\qgis\bin;$py;$py\Scripts;$env:PATH"
$env:PYTHONHOME = $py
$env:PROJ_LIB = "$q\share\proj"
$env:PROJ_DATA = "$q\share\proj"
$env:GDAL_DATA = "$q\apps\gdal\share\gdal"
$root = Split-Path -Parent $PSScriptRoot
$env:PYTHONPATH = "$root\deps;$root;$env:PYTHONPATH"
& "$py\python.exe" -W ignore @args
