# GXTK7 cross-platform SDK

This builds the upstream `QtQuick.Controls.Gxde 1.0` module, not an imitation or replacement registration. `sources.json` pins [GXTK7](https://github.com/GXDE-OS/GXTK7/tree/c69c9a0e4ac39a3521f990e241ef0cd4adf71623), [Bernese](https://github.com/GXDE-OS/gxde-bernese/tree/dd60c1188281a88333e26158e75cb26ce12d376a) and GXTK7’s vendored QWindowKit. `prepare.py` reads Git blobs into a separate build directory; it neither downloads sources nor writes to either checkout. Linux uses the pinned upstream platform implementation. The desktop patch is only applied on Windows/macOS.

## Build, install and consume

Use Qt 6.10 or later with matching public **and private** development headers, QML tooling and Qt Quick Controls. On Linux the upstream libraries also need Qt DBus, X11, xcb/randr, Wayland and wayland-scanner. For cross-compilation pass the target Qt kit’s toolchain and the corresponding host Qt tools to both configure commands. On macOS select an installed target SDK and the architecture matching the deployed Qt. These commands do not install to the system:

```sh
cmake -S "$GX7_SOURCE" -B build-gx7 -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DGX7_GXTK7_SOURCE="$GXTK7_REPO" -DGX7_BERNESE_SOURCE="$BERNESE_REPO" \
  -DCMAKE_INSTALL_PREFIX="$PREFIX" -DCMAKE_INSTALL_LIBDIR=lib
cmake --build build-gx7
cmake --install build-gx7
cmake -S "$GX7_SOURCE/tests" -B build-consumer -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DGX7_QML_ROOT="$PREFIX/qml" -DGX7_EVIDENCE_DIR="$EVIDENCE"
cmake --build build-consumer --target gx7-installed-consumer
ctest --test-dir build-consumer --output-on-failure
```

For the interactive window, add `-DGX7_BUILD_WINDOW=ON` to the SDK configure command. Building `--target gx7-window` also builds the genuine plugin. After installation run `bin/gx7-window` (Windows: `bin/gx7-window.exe`) or `gx7-window.app` on macOS with the matching Qt kit available. Keep the SDK layout together when moving it. The same window selects light, dark or system appearance, requests blur, and lets you explicitly compare GXTK7’s 12-DIP corners with 8 DIP. A declined backdrop stays opaque. Compare the actual composited window, not just the switch or API result.

The consumer links to Qt, not GXTK7. Give the application the installed QML import **root**, `PREFIX/qml`, and select `QtQuick.Controls.Gxde` before loading controls. The QML plugin, `qmldir` and type information live under `qml/QtQuick/Controls/Gxde`. The backing library and native Bernese are separate shared images: `bin` on Windows, the configured relative library directory elsewhere. The C++ dependency is `find_package(GxdeBerneseQt6 0.1.1 CONFIG REQUIRED)`, target `GxdeBernese::Qt6`; Bernese is not a QML URI. Do not copy a Linux plugin to another OS or add a fallback module of the same name.

For deployment read `share/gxde-gxtk7-cross/layout.json`: paths are relative to the installed prefix. `files` identifies each image/metadata/notice by role and hashes the installed bytes, `links` records library aliases, and `embedded` hashes the actual resource compiler inputs (not the bytes of a signed image). Verify target machine type and binary dependencies separately. Preserve plugin layout, notices and aliases during relocation. Put DLLs in the Windows application's loader path and supply matching Qt libraries, native platform plugins and QML imports; on macOS deploy and sign inside-out after fixing dependency paths. An SDK install is not a packaged application, native installation, or GUI acceptance.

CI can run `ctest --test-dir build-consumer -C Release -L sdk-inspection --output-on-failure` on the build host. This checks all three installed images against the kit target and the SDK manifest before a native CTest run can load the plugin. For an independent target use `tests/inspect-installed.py --qml-root PREFIX/qml --platform macos --arch arm64 --arch x86_64`; repeated `--arch` values specify the **exact** set, not merely an acceptable slice. Mach-O slices must declare macOS rather than iOS, Catalyst or a simulator. Cross builds register only static inspection; on a native runner use the unfiltered CTest command above. Windows runtime tests locate the SDK DLLs from the installed manifest and the Qt DLLs from the selected kit without changing the system path. A static pass is not a native launch.

## Platform behavior by class

| Class / API | Windows | macOS |
|---|---|---|
| `GXMainWindow`, `GXTitleBar`, `GXWindowAgent` | Upstream QWK Win32 hit-testing, draggable title, resize, caption controls and system menu. Client fallback retains original themed title and shadow. | Upstream QWK Cocoa with GX title controls, not duplicate traffic lights; AppKit provides the target-window menu. |
| `GXAbstractDialog`, `GXDialog`, `GXAboutDialog`, `GXSettingsDialog` | Same upstream transient/modal windows, editors, shortcuts and close behavior. Frame and blur results are per window. | Same controls and modality; on a titled AppKit surface an unsupported explicit radius retains client decoration. |
| `WindowEffects`: frame/radius | DWM can own the real Win11 frame for supported square/4/8-DIP corner styles. The 12-DIP main-window default is not silently rounded to 8. | AppKit owns default clipping/shadow only on an actual titled/full-size window with QWK attached. Radius 0 releases a custom mask; a nonzero exact native radius is not claimed. |
| `WindowEffects`: blur, menu | Win11 build 22621+ transient acrylic, eligible whole-client requests only. Policy, inactive/remote windows, Wine, unsupported shapes or partial requests decline; the control uses its opaque palette. | Window-local, non-interactive `NSVisualEffectView`, logical region masks and native appearance. Reduce Transparency declines blur; palette fill is restored. No desktop capture. |
| `GxdeTheme`, `GxdePalette`, `GXMainWindowBackground` | Qt system color-scheme notifications, local theme override and native configuration locations. | Same upstream palette and per-process follow/override behavior; no global appearance change. |
| `TopLevelWindowClassAt`, positioning | Non-owning HWND enumeration/lookup and native-coordinate conversion; no synthetic input or activation. | AppKit hit-test in Quartz global points; foreign windows return empty, without requesting accessibility access. |
| Other controls, internal implementation types, images | Upstream QML registrations, embedded assets and public Qt implementations. | Same registrations, resource URLs, asset bytes and Qt implementations. |

The exact per-type and per-asset contract is [`tests/upstream-inventory.json`](tests/upstream-inventory.json). Public/internal visibility, concrete C++ registrations, installed plugin identity, loaded backing image and resource bytes can be checked with `--mode inventory`. `--mode exercise` opens the real main window, settings and dialogs. Linux uses a private X server, session bus and profile; the native-input checks need Openbox, xdotool and xprop. To inspect cross-compiled images without loading them, use `tests/inspect-installed.py --qml-root PREFIX/qml --qt-version VERSION --evidence result.json`. Static inspection does not establish that a control rendered or that system decorations, accessibility policies, mixed-DPI transitions or gestures work on a native desktop.

## Redistribution

The source and binary notice set covers GXTK7 and Bernese (GPL-3.0-or-later), the upstream Deepin assets with their file-specific attribution, and vendored QWindowKit (Apache-2.0). The consumer must preserve all five notices under `share/doc/gxde-gxtk7-cross` and meet the corresponding source obligations. Gallery examples, their fonts/pictures, and separate product branding are not SDK inputs. The SDK does not grant additional rights to those works.
