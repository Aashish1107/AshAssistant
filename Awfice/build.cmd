@echo off
rem Builds awfice.exe on Windows. Needs Go 1.26 or newer: https://go.dev/dl/
cd /d "%~dp0"
go build -trimpath -ldflags "-s -w" -o awfice.exe .
if errorlevel 1 (
  echo.
  echo The build failed. Check that Go is installed: run "go version" in a new window.
  exit /b 1
)
echo.
echo Built awfice.exe. Double-click it to start Awfice.
