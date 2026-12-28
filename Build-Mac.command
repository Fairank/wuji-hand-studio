#!/bin/bash
# A local, ARM64-only build. Never installs system packages or starts a VM.
set -euo pipefail
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/opt/homebrew/opt/python@3.12/bin:/Library/Frameworks/Python.framework/Versions/3.12/bin:/usr/local/bin:$PATH"
export PYTHONDONTWRITEBYTECODE=1 WUJI_TELEMETRY_DISABLE=1 WUJI_NO_UPDATE_CHECK=1
export WUJI_CLI_AUTO_CHECK=0 WUJI_APP_AUTO_CHECK=0
if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
  echo '请使用 Apple 芯片 Mac 原生终端，关闭 Rosetta 后重试。'
  exit 2
fi
if [[ "$(sw_vers -productVersion | cut -d. -f1)" -lt 14 ]]; then
  echo '此版本需要 macOS 14 或更高版本。'
  exit 2
fi
if ! command -v python3.12 >/dev/null || ! command -v qemu-img >/dev/null; then
  echo '需要原生 Python 3.12 和 qemu-img。安装 Homebrew 后可运行 brew install python@3.12 qemu'
  exit 2
fi
if ! xcode-select -p >/dev/null 2>&1; then
  echo '请先安装 Apple Command Line Tools，可运行 xcode-select --install。'
  exit 2
fi
python3.12 -I -c 'import platform,sys; assert sys.version_info[:2]==(3,12) and platform.machine()=="arm64", "Python 3.12 arm64 required"'
if [[ -L .venv-macos-build || -L build || -L dist || -L runtime_payload ]]; then
  echo '检测到构建目录被重定向，请解压到新文件夹。'
  exit 2
fi
python3.12 -I -m venv .venv-macos-build
PY="$PWD/.venv-macos-build/bin/python"
export WUJI_STUDIO_DATA="$PWD/build/check-data" WUJI_OFFICIAL_CLI_DATA="$PWD/build/check-cli"
"$PY" -m pip install --disable-pip-version-check -r requirements-build.txt
"$PY" prepare_official_terminal.py --check
"$PY" prepare_official_viewer.py
"$PY" scripts/prepare_macos_payload.py
"$PY" build.py
"$PY" scripts/verify_macos_bundle.py
echo '本地构建与校验通过。应用位于 dist/HandWorkbench.app。'
if [[ -z "${CI:-}" ]]; then /usr/bin/open -R "$PWD/dist/HandWorkbench.app"; fi
