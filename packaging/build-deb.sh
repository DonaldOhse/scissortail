#!/bin/sh
# Build the Scissortail .deb. Needs dpkg-deb and gettext.
# Usage: packaging/build-deb.sh [output directory]
set -eu
umask 022
cd "$(dirname "$0")/.."
OUT=$(mkdir -p "${1:-dist}" && cd "${1:-dist}" && pwd)
PKG=scissortail-radio-programmer
VERSION=$(sed -n "s/^APP_VERSION = '\(.*\)'/\1/p" chirp/branding.py)
ROOT=$(mktemp -d)
trap 'rm -rf "$ROOT"' EXIT
chmod 755 "$ROOT"
LIB="$ROOT/usr/share/$PKG"
mkdir -p "$LIB" "$ROOT/usr/bin" "$ROOT/DEBIAN" "$ROOT/usr/share/applications" \
    "$ROOT/usr/share/icons/hicolor/256x256/apps" \
    "$ROOT/usr/share/icons/hicolor/scalable/apps" "$ROOT/usr/share/doc/$PKG"
cp -r chirp "$LIB/"
find "$LIB" -name __pycache__ -prune -exec rm -rf {} +
# Compile translations that were not already compiled (needs gettext)
for po in chirp/locale/*.po; do
    lang=$(basename "$po" .po)
    mo="$LIB/chirp/locale/$lang/LC_MESSAGES/CHIRP.mo"
    if [ ! -f "$mo" ]; then
        mkdir -p "$(dirname "$mo")"
        msgfmt -o "$mo" "$po"
    fi
done
# Translation sources and build files are not needed at runtime
find "$LIB/chirp/locale" -type f ! -name '*.mo' -delete
find "$LIB" -name '*.xcf' -delete
mv "$LIB/chirp/share/scissortail.desktop" "$ROOT/usr/share/applications/"
cp chirp/share/scissortail.png "$ROOT/usr/share/icons/hicolor/256x256/apps/"
cp chirp/share/scissortail.svg "$ROOT/usr/share/icons/hicolor/scalable/apps/"
cp README.md "$ROOT/usr/share/doc/$PKG/"
cat > "$ROOT/usr/share/doc/$PKG/copyright" <<EOF
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: Scissortail Radio Programmer
Comment: A fork of CHIRP, https://www.chirpmyradio.com

Files: *
Copyright: 2008-2026 Dan Smith and the CHIRP contributors
 2026 the Scissortail contributors
License: GPL-3+
 On Debian systems the full text of the GNU General Public License
 version 3 is in /usr/share/common-licenses/GPL-3. Individual files name
 their authors, and some are available under GPL version 2 or later.
EOF
launcher() {
    cat > "$ROOT/usr/bin/$1" <<EOF
#!/usr/bin/python3
import sys
# Our own copy comes first, so an installed CHIRP is never used by mistake
sys.path.insert(0, '/usr/share/$PKG')
from $2 import $3  # noqa: E402
sys.exit($3())
EOF
    chmod 755 "$ROOT/usr/bin/$1"
}
launcher scissortail chirp.wxui chirpmain
launcher scissortail-cli chirp.cli.main main
cat > "$ROOT/DEBIAN/control" <<EOF
Package: $PKG
Version: $VERSION
Section: hamradio
Priority: optional
Architecture: all
Maintainer: W5DRO <donald@w5dro.com>
Homepage: https://github.com/DonaldOhse/scissortail
Installed-Size: $(du -sk "$ROOT/usr" | cut -f1)
Depends: python3 (>= 3.10), python3-wxgtk4.0, python3-serial, python3-requests, python3-yattag, python3-suds, python3-lark
Description: Program amateur and two-way radios
 Scissortail reads, edits and writes the channels and settings of hundreds
 of radio models. It is a free, open-source fork of CHIRP and can be
 installed alongside it.
 .
 To use a programming cable, your user must be in the dialout group.
EOF
cat > "$ROOT/DEBIAN/postinst" <<EOF
#!/bin/sh
set -e
if [ "\$1" = configure ] && command -v py3compile >/dev/null; then
    py3compile -p $PKG /usr/share/$PKG || true
fi
EOF
cat > "$ROOT/DEBIAN/prerm" <<EOF
#!/bin/sh
set -e
if command -v py3clean >/dev/null; then
    py3clean -p $PKG || true
fi
rm -rf /usr/share/$PKG/chirp/__pycache__
EOF
chmod 755 "$ROOT/DEBIAN/postinst" "$ROOT/DEBIAN/prerm"
chmod -R u+rwX,go+rX,go-w "$ROOT/usr"
dpkg-deb --root-owner-group -Zxz --build "$ROOT" "$OUT/${PKG}_${VERSION}_all.deb"
