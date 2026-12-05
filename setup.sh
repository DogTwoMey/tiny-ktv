#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"
command -v uv >/dev/null || { echo "Install uv first."; exit 1; }
command -v dotnet >/dev/null || { echo "Install .NET 10 SDK first."; exit 1; }
command -v npm >/dev/null || { echo "Install Node.js 22.12 or later first."; exit 1; }
git submodule update --init vendor/downkyicore
uv venv --python 3.12 .venv
case "$(uname -s):$(uname -m)" in
    Darwin:arm64) uv pip sync --python .venv/bin/python requirements-macos.lock ;;
    Linux:x86_64) uv pip sync --python .venv/bin/python requirements-linux.lock ;;
    *) echo "Unsupported architecture; use requirements-core.lock or connect via browser."; exit 1 ;;
esac
dotnet publish bridge/BiliKtv.Bridge.csproj -c Release -o .build
npm --prefix web ci
npm --prefix web run build
echo "Ready. Run: sh start.sh (or sh start.sh --lan)"
