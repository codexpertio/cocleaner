#!/bin/sh
# Builds dist/CoCleaner-Setup-<version>.exe. Run in an MSYS2 UCRT64 shell with the packages
# gtk4, libadwaita, python-gobject and pyinstaller, and with Inno Setup 6 installed.
set -eu
cd "$(dirname "$0")/../.."
version=$(python -c "import cocleaner; print(cocleaner.__version__)" | tr -d '\r')
pyinstaller --noconfirm packaging/windows/cocleaner.spec
MSYS2_ARG_CONV_EXCL='*' "${ISCC:-/c/Program Files (x86)/Inno Setup 6/ISCC.exe}" /Q "/DVersion=$version" packaging/windows/installer.iss
