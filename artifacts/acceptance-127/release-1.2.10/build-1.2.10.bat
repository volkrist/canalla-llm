@echo off
call "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\Common7\Tools\VsDevCmd.bat" -arch=x64
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build-1.2.10.ps1"
exit /b %ERRORLEVEL%
