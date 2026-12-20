#!/bin/sh
# Debian 13, offline after fetching the two pinned files from
# https://deb.debian.org/debian/pool/main/l/labwc/ . In a disposable builder:
# apt install build-essential debhelper cmake libcairo2-dev libdrm-dev libglib2.0-dev \
#   libinput-dev liblzma-dev libpango1.0-dev libpng-dev librsvg2-dev libsfdo-dev \
#   libwlroots-0.18-dev libxkbcommon-dev libxml2-dev meson pkgconf wayland-protocols
# ./build-labwc-deb.sh INPUT_DIR NEW_OUTPUT_DIR
# Rebuild the emitted source with dpkg-source -x *.dsc, then dpkg-buildpackage -us -uc -b.
set -eu
umask 022
here=$(dirname "$(realpath "$0")")
inputs=$(realpath "$1")
mkdir "$2"
cd "$2"
orig=labwc_0.8.3.orig.tar.gz
delta=labwc_0.8.3-1.debian.tar.xz
cp "$inputs/$orig" gxde-labwc_0.8.3.orig.tar.gz
cp "$inputs/$delta" "$delta"
sha256sum -c - <<EOF
746be2ff2d0c0c0b795c97fa24c7058f75586685c88a1194c243b6a846f938a5  gxde-labwc_0.8.3.orig.tar.gz
52c46f0bf3b4b4186f3111b2a882fd1a0938d4e9995b3a1db1d941b28b32bc43  $delta
EOF
src=gxde-labwc-0.8.3
mkdir -p "$src/debian/patches"
tar -xzf gxde-labwc_0.8.3.orig.tar.gz -C "$src" --strip-components=1
tar -xJf "$delta" -C "$src" debian/copyright debian/source/format
rm "$delta"
cd "$src"
patch=labwc-0.8.3-dnd-focus.patch
cp "$here/$patch" debian/patches/
# Include the same protocol definition used by the desktop in the source package.
xml=gxde-drop-focus-v1.xml
diff -u --label /dev/null --label "b/protocols/$xml" /dev/null "$here/../protocols/$xml" >> "debian/patches/$patch" || test "$?" = 1
printf '%s\n' "$patch" > debian/patches/series
cat > debian/changelog <<'EOF'
gxde-labwc (0.8.3-1+gxde2) trixie; urgency=medium

  * Require a matching destination and completed Wayland transfer before focus.

 -- GXDE AIOS <local-build@invalid>  Mon, 21 Dec 2026 00:00:00 +0000
EOF
cat > debian/control <<'EOF'
Source: gxde-labwc
Section: x11
Priority: optional
Maintainer: GXDE AIOS <local-build@invalid>
Rules-Requires-Root: no
Build-Depends: debhelper-compat (= 13), cmake, libcairo2-dev, libdrm-dev,
 libglib2.0-dev, libinput-dev, liblzma-dev, libpango1.0-dev, libpng-dev,
 librsvg2-dev, libsfdo-dev, libwlroots-0.18-dev (>= 0.18.1),
 libxkbcommon-dev, libxml2-dev, meson, pkgconf, wayland-protocols

Package: gxde-labwc
Architecture: any
Depends: xwayland, ${misc:Depends}, ${shlibs:Depends}
Description: optional Labwc compositor with drag destination focus support
 Run /usr/libexec/gxde-labwc/labwc explicitly. No session entry,
 compositor selection or system Labwc configuration is installed.
EOF
cat > debian/rules <<'EOF'
#!/usr/bin/make -f
export DEB_BUILD_MAINT_OPTIONS = hardening=+all
%:
	dh $@ --buildsystem=meson --builddirectory=build

override_dh_auto_configure:
	dh_auto_configure -- -Dman-pages=disabled -Dnls=disabled -Dxwayland=enabled --wrap-mode=nodownload

override_dh_auto_install:
	install -Dm755 build/labwc debian/gxde-labwc/usr/libexec/gxde-labwc/labwc
EOF
chmod 755 debian/rules
exec dpkg-buildpackage -us -uc -sa
