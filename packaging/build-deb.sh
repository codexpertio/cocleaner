#!/bin/bash
# Builds dist/ubuntu-cleaner_<version>_all.deb
set -euo pipefail
cd "$(dirname "$0")/.."
umask 022
version=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' ubuntu_cleaner/__init__.py)
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT

lib=$root/usr/lib/python3/dist-packages
mkdir -p "$lib" "$root/DEBIAN" "$root/usr/share/doc/ubuntu-cleaner" dist
find ubuntu_cleaner -name '*.py' -exec install -Dm644 '{}' "$lib/{}" \;
install -Dm755 packaging/ubuntu-cleaner "$root/usr/bin/ubuntu-cleaner"
install -Dm755 packaging/ubuntu-cleaner-helper "$root/usr/libexec/ubuntu-cleaner-helper"
install -Dm644 packaging/io.github.ubuntu_cleaner.desktop -t "$root/usr/share/applications"
install -Dm644 packaging/io.github.ubuntu_cleaner.policy -t "$root/usr/share/polkit-1/actions"
install -Dm644 packaging/ubuntu-cleaner.svg -t "$root/usr/share/icons/hicolor/scalable/apps"
install -m644 README.md "$root/usr/share/doc/ubuntu-cleaner/README.md"
cat > "$root/usr/share/doc/ubuntu-cleaner/copyright" <<'COPYRIGHT'
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Source: https://github.com/mukto90/ubuntu-cleaner

Files: *
Copyright: 2026 mukto90
License: GPL-3
 On Debian and Ubuntu systems, the full text of the GNU General Public
 License version 3 is in /usr/share/common-licenses/GPL-3.
COPYRIGHT

cat > "$root/DEBIAN/control" <<CONTROL
Package: ubuntu-cleaner
Version: $version
Architecture: all
Maintainer: Ubuntu Cleaner <root@localhost>
Installed-Size: $(du -sk --apparent-size "$root/usr" | cut -f1)
Depends: python3 (>= 3.12), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1 (>= 1.5), pkexec, polkitd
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
    py3compile -p ubuntu-cleaner
fi
POSTINST
cat > "$root/DEBIAN/prerm" <<'PRERM'
#!/bin/sh
set -e
if command -v py3clean >/dev/null; then
    py3clean -p ubuntu-cleaner
fi
PRERM
chmod 755 "$root/DEBIAN/postinst" "$root/DEBIAN/prerm"
chmod 755 "$root"
dpkg-deb --root-owner-group --build "$root" "dist/ubuntu-cleaner_${version}_all.deb"
