#!/bin/sh
# Builds Awfice into dist/: awfice.exe for Windows, plus one for this computer.
# Needs Go 1.26 or newer. Set VERSION to stamp a version number.
set -e
cd "$(dirname "$0")"
VERSION=${VERSION:-dev}
FLAGS="-s -w -X main.version=$VERSION"
GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build -trimpath -ldflags "$FLAGS" -o dist/awfice.exe .
CGO_ENABLED=0 go build -trimpath -ldflags "$FLAGS" -o dist/awfice .
echo "Built dist/awfice.exe (Windows) and dist/awfice (this computer)."
