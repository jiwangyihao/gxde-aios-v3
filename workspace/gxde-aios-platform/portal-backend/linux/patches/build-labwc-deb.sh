#!/bin/sh
# Debian 13: fetch the four named files from https://deb.debian.org/debian/pool/main/
# (l/labwc/ and w/wlroots/). Install build-essential and the Build-Depends below
# in a disposable builder, then run offline:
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
wlr=wlroots_0.18.2.orig.tar.bz2
wlr_delta=wlroots_0.18.2-3.debian.tar.xz
component=gxde-labwc_0.8.3.orig-wlroots.tar.bz2
cp "$inputs/$wlr" "$component"
cp "$inputs/$wlr_delta" "$wlr_delta"
cp "$inputs/$orig" gxde-labwc_0.8.3.orig.tar.gz
cp "$inputs/$delta" "$delta"
sha256sum -c - <<EOF
746be2ff2d0c0c0b795c97fa24c7058f75586685c88a1194c243b6a846f938a5  gxde-labwc_0.8.3.orig.tar.gz
52c46f0bf3b4b4186f3111b2a882fd1a0938d4e9995b3a1db1d941b28b32bc43  $delta
a28061f7778f28f7be377fd4d6f0ebd58cb2a63b52460e9fde28e2ab43e80cab  $component
4f8f1dc33b20e98ecb39667138faf31b700d72f3e327b54c869ed4db5d245056  $wlr_delta
EOF
src=gxde-labwc-0.8.3
mkdir -p "$src/debian/patches"
tar -xzf gxde-labwc_0.8.3.orig.tar.gz -C "$src" --strip-components=1
tar -xJf "$delta" -C "$src" debian/copyright debian/source/format
mkdir "$src/wlroots"
tar -xjf "$component" -C "$src/wlroots" --strip-components=1
tar -xJOf "$wlr_delta" debian/copyright > "$src/debian/wlroots.copyright"
rm "$delta" "$wlr_delta"
cd "$src"
patch=labwc-0.8.3-dnd-focus.patch
wlr_patch=wlroots-0.18.2-offer-finish.patch
cp "$here/$patch" "$here/$wlr_patch" debian/patches/
escape_patch=wlroots-0.18.2-dnd-escape.patch
# The standalone patch targets the wlroots tree, vendored here under wlroots/.
sed 's|^--- a/|--- a/wlroots/|; s|^+++ b/|+++ b/wlroots/|' "$here/$escape_patch" > "debian/patches/$escape_patch"
# Include the same protocol definition used by the desktop in the source package.
xml=gxde-drop-focus-v1.xml
diff -u --label /dev/null --label "b/protocols/$xml" /dev/null "$here/../protocols/$xml" >> "debian/patches/$patch" || test "$?" = 1
printf '%s\n' "$patch" "$wlr_patch" "$escape_patch" > debian/patches/series
cat > debian/changelog <<'EOF'
gxde-labwc (0.8.3-1+gxde5) trixie; urgency=medium

  * Link private wlroots 0.18.2 and focus only on validated offer finish.
  * Cancel pending drags on Escape in the wlroots keyboard grab.

 -- GXDE AIOS <local-build@invalid>  Mon, 21 Dec 2026 00:00:00 +0800
EOF
cat > debian/control <<'EOF'
Source: gxde-labwc
Section: x11
Priority: optional
Maintainer: GXDE AIOS <local-build@invalid>
Rules-Requires-Root: no
Build-Depends: debhelper-compat (= 13), cmake, libcairo2-dev, libdrm-dev,
 libglib2.0-dev, libinput-dev, liblzma-dev, libpango1.0-dev, libpng-dev,
 librsvg2-dev, libsfdo-dev, hwdata, libdisplay-info-dev, libegl-dev, libgbm-dev,
 libgles-dev, liblcms2-dev, libliftoff-dev, libpixman-1-dev, libseat-dev,
 libudev-dev, libwayland-dev (>= 1.23), libxcb1-dev, libxcb-composite0-dev,
 libxcb-dri3-dev, libxcb-errors-dev, libxcb-ewmh-dev, libxcb-icccm4-dev,
 libxcb-image0-dev, libxcb-present-dev, libxcb-render-util0-dev, libxcb-render0-dev,
 libxcb-res0-dev, libxcb-shm0-dev, libxcb-xfixes0-dev, libxcb-xinput-dev,
 libxkbcommon-dev, libxml2-dev, meson, pkgconf, wayland-protocols (>= 1.35), xwayland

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

execute_before_dh_auto_configure:
	ln -sfn ../wlroots subprojects/wlroots

execute_after_dh_auto_clean:
	rm -f subprojects/wlroots

override_dh_auto_configure:
	dh_auto_configure -- -Dman-pages=disabled -Dnls=disabled -Dxwayland=enabled --wrap-mode=nodownload \
		--force-fallback-for=wlroots-0.18 -Dwlroots:default_library=static \
		-Dwlroots:examples=false -Dwlroots:renderers=gles2

override_dh_auto_install:
	readelf -dW build/labwc > build/dynamic.txt
	nm -D build/labwc > build/imports.txt
	! grep -E 'NEEDED.*libwlroots|wl_display_add_protocol_logger|wl_protocol_logger_destroy' build/dynamic.txt build/imports.txt
	install -Dm644 debian/wlroots.copyright debian/gxde-labwc/usr/share/doc/gxde-labwc/wlroots.copyright
	install -Dm755 build/labwc debian/gxde-labwc/usr/libexec/gxde-labwc/labwc
EOF
chmod 755 debian/rules
exec dpkg-buildpackage -us -uc -sa
