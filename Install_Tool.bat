@echo off
rem Double-click to install the Euphrates Flood Monitor plugin into QGIS (close QGIS first).
echo Installing the Euphrates Flood Monitor plugin...
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install_qgis_plugin.ps1"
echo.
pause
