@echo off
set "FF_FORGEFORM_LAUNCHER=%~dp0launch-gui.ps1"
start "ForgeForm" powershell -NoProfile -STA -WindowStyle Hidden -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; try { & $env:FF_FORGEFORM_LAUNCHER } catch { Add-Type -AssemblyName PresentationFramework; [void][System.Windows.MessageBox]::Show($_.Exception.Message, 'ForgeForm startup failed') }"
