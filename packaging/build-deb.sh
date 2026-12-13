#!/bin/bash
# Builds dist/cocleaner_<version>_all.deb
set -euo pipefail
cd "$(dirname "$0")/.."
umask 022
version=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' cocleaner/__init__.py)
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT

lib=$root/usr/lib/python3/dist-packages
mkdir -p "$lib" "$root/DEBIAN" "$root/usr/share/doc/cocleaner" dist
find cocleaner -name '*.py' -not -path 'cocleaner/windows/*' -exec install -Dm644 '{}' "$lib/{}" \;
install -Dm755 packaging/cocleaner "$root/usr/bin/cocleaner"
install -Dm755 packaging/cocleaner-helper "$root/usr/libexec/cocleaner-helper"
install -Dm644 packaging/io.github.mukto90.cocleaner.desktop -t "$root/usr/share/applications"
install -Dm644 packaging/io.github.mukto90.cocleaner.policy -t "$root/usr/share/polkit-1/actions"
install -Dm644 packaging/cocleaner.svg -t "$root/usr/share/icons/hicolor/scalable/apps"
install -m644 README.md "$root/usr/share/doc/cocleaner/README.md"
cat > "$root/usr/share/doc/cocleaner/copyright" <<'COPYRIGHT'
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Source: https://github.com/codexpertio/cocleaner

Files: *
Copyright: 2026 mukto90
License: GPL-3
 On Debian and Ubuntu systems, the full text of the GNU General Public
 License version 3 is in /usr/share/common-licenses/GPL-3.
COPYRIGHT

cat > "$root/DEBIAN/control" <<CONTROL
Package: cocleaner
Version: $version
Architecture: all
Maintainer: CoCleaner <root@localhost>
Installed-Size: $(du -sk --apparent-size "$root/usr" | cut -f1)
Depends: python3 (>= 3.10), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1 (>= 1.1), pkexec, polkitd | policykit-1, ca-certificates
Recommends: libnotify-bin
Section: admin
Priority: optional
Description: Clean caches and leftovers, uninstall apps, free memory
 Shows what can be removed and how much space it frees, then removes only
 what you approve. Uninstalls APT, Snap, Flatpak and AppImage apps together
 with the data they leave behind.
CONTROL
cat > "$root/DEBIAN/postinst" <<'POSTINST'
#!/bin/sh
set -e
if [ "$1" = configure ] && command -v py3compile >/dev/null; then
    py3compile -p cocleaner
fi
POSTINST
cat > "$root/DEBIAN/prerm" <<'PRERM'
#!/bin/sh
set -e
if command -v py3clean >/dev/null; then
    py3clean -p cocleaner
fi
PRERM
chmod 755 "$root/DEBIAN/postinst" "$root/DEBIAN/prerm"
chmod 755 "$root"
dpkg-deb --root-owner-group --build "$root" "dist/cocleaner_${version}_all.deb"
