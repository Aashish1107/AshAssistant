@echo off
rem Build AshCode.exe on Windows with MinGW GCC (for MSYS2: run from the UCRT64 shell, or add
rem C:\msys64\ucrt64\bin to PATH). The result goes next to the ashcode folder.
cd /d "%~dp0"
windres ashcode.rc -O coff -o ashcode_res.o || goto :fail
gcc -municode -O2 -s -static -static-libgcc -o ..\AshCode.exe launcher.c ashcode_res.o || goto :fail
del ashcode_res.o
echo Built %~dp0..\AshCode.exe
exit /b 0
:fail
echo Build failed: gcc and windres must be on PATH.
exit /b 1
