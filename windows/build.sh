#!/bin/sh
# Cross-compile AshCode.exe on Linux (needs gcc-mingw-w64-x86-64). On Windows use build.cmd.
set -e
cd "$(dirname "$0")"
x86_64-w64-mingw32-windres ashcode.rc -O coff -o ashcode_res.o
x86_64-w64-mingw32-gcc -municode -O2 -s -Wall -Wextra -static -static-libgcc -o ../AshCode.exe launcher.c ashcode_res.o
rm -f ashcode_res.o
echo "built $(cd .. && pwd)/AshCode.exe"
