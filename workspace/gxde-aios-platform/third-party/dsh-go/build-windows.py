# SPDX-License-Identifier: AGPL-3.0-only
r"""Build only the DSH Go v2.1.0 Windows x64 runner for personal use.

With Git, Python 3.11+ and VS 2022 Desktop C++ (including Windows SDK):
    py build-windows.py
Or prepare on a connected machine with `python build-windows.py --prepare DIR`,
then run DIR\build.cmd on Windows with VS. Use the new executable as dsh_go.exe
in a separate copy of the official Windows x64 2.1.0 runtime. Do not redistribute
it with upstream branding (see upstream ASSETS.md).
"""

import argparse
import hashlib
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

UPSTREAM = "https://github.com/ccch1mneyyy/dsh-Go.git"
REVISION = "605d8742fd3441e8242e39ae1f65b8e4abe0f572"
PATCH = Path(__file__).with_name("patches") / "v2.1.0-windows-close.patch"
# Flutter 3.47.7, the SDK pinned in upstream .github/workflows/ci.yml.
ENGINE = "https://storage.googleapis.com/flutter_infra_release/flutter/deb287481e3ce9468f3434937ced4240a70539ca"
ARCHIVES = {
    "windows-x64-release/windows-x64-flutter.zip": "81dbfcd5d81056fddaa57f620d68067be98e8e0ec307369b9ab2df23e8882847",
    "windows-x64/flutter-cpp-client-wrapper.zip": "e0b05eaad8f85efa3614d06c64447ccedde0828f690593fd3b1919598639829b",
}

# Same runner, resources and wrapper sources as app/windows. Avoid flutter_assemble:
# the unmodified AOT app, plugin DLLs and Node come from the user's official runtime.
BUILD = r'''@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if exist dsh_go.exe (echo Refusing to overwrite dsh_go.exe & exit /b 1)
set "VSDIR="
for /f "usebackq tokens=*" %%i in (`"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VSDIR=%%i"
if not defined VSDIR (echo Install Visual Studio Desktop development with C++. & exit /b 1)
call "%VSDIR%\VC\Auxiliary\Build\vcvars64.bat" || exit /b 1
for %%f in (*.def) do lib /nologo /machine:x64 /def:%%f /out:%%~nf.lib || exit /b 1
set W=app\windows
set C=cpp_client_wrapper
cd %W%\runner || exit /b 1
rc /nologo /d FLUTTER_VERSION_MAJOR=2 /d FLUTTER_VERSION_MINOR=1 /d FLUTTER_VERSION_PATCH=0 /d FLUTTER_VERSION_BUILD=1 /d FLUTTER_VERSION=\"2.1.0+1\" /fo ..\..\..\Runner.res Runner.rc || exit /b 1
cd ..\..\.. || exit /b 1
cl /nologo /std:c++17 /FS /EHsc /utf-8 /O2 /MD /MP4 /Zi /W4 /WX /wd4100 ^
 /DNOMINMAX /DUNICODE /D_UNICODE /D_HAS_EXCEPTIONS=0 /DNDEBUG /I. /I%W% /I%C%\include /Iinclude ^
 %W%\runner\main.cpp %W%\runner\win32_window.cpp %W%\runner\flutter_window.cpp ^
 %W%\runner\windows_tray.cpp %W%\runner\utils.cpp %W%\runner\firewall_elevation.cpp ^
 %W%\flutter\generated_plugin_registrant.cc %C%\core_implementations.cc %C%\standard_codec.cc ^
 %C%\flutter_engine.cc %C%\flutter_view_controller.cc /Fedsh_go.exe /link /SUBSYSTEM:WINDOWS ^
 /MACHINE:X64 /MANIFEST:EMBED /MANIFESTINPUT:%W%\runner\runner.exe.manifest ^
 /DEBUG:FULL /INCREMENTAL:NO /PDBALTPATH:%%_PDB%% /OPT:REF /OPT:ICF ^
 Runner.res *.lib user32.lib gdi32.lib shell32.lib ole32.lib dwmapi.lib advapi32.lib uuid.lib || exit /b 1
'''


def download(url, digest, dest):
    with urllib.request.urlopen(url, timeout=60) as response, dest.open("wb") as output:
        shutil.copyfileobj(response, output)
    with dest.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != digest:
            raise ValueError(f"SHA-256 mismatch: {url}")


def prepare(work, scratch):
    subprocess.run(["git", "clone", "--depth=1", "--filter=blob:none", "--no-checkout",
                    "--branch=v2.1.0", UPSTREAM, work], check=True)
    git = ["git", "-C", work, "-c", "core.autocrlf=false"]
    if subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip() != REVISION:
        raise ValueError("Upstream tag no longer matches the patch base")
    subprocess.run([*git, "checkout", "HEAD", "--", "app/windows", "app/pubspec.lock"], check=True)
    # main.cpp is CRLF even on Unix; let Git read the mixed-EOL patch verbatim.
    subprocess.run([*git, "apply", PATCH.resolve()], check=True)

    for name, sha in ARCHIVES.items():
        download(f"{ENGINE}/{name}", sha, scratch)
        with zipfile.ZipFile(scratch) as archive:
            for member in archive.namelist():
                if member.endswith((".h", ".cc", ".lib")):
                    archive.extract(member, work)

    # The pinned registrant uses one exported C entry point per plugin DLL.
    lock = (work / "app/pubspec.lock").read_text(encoding="utf-8")
    registry = (work / "app/windows/flutter/generated_plugin_registrant.cc").read_text(encoding="utf-8")
    for header in re.findall(r"#include <([^>]+)>", registry):
        pkg = header.split("/")[0]
        spec = re.search(rf"^  {pkg}:\n((?:    .+\n)+)", lock, re.M)[1]
        version = re.search(r'version: "([^"]+)"', spec)[1]
        digest = re.search(r'sha256: "?([0-9a-f]{64})', spec)[1]
        download(f"https://pub.dev/api/archives/{pkg}-{version}.tar.gz", digest, scratch)
        path = work / "include" / header
        path.parent.mkdir(parents=True, exist_ok=True)
        prefix = "windows/" if pkg == "flutter_webrtc" else "windows/include/"
        with tarfile.open(scratch) as archive:
            path.write_bytes(archive.extractfile(prefix + header).read())
        symbol = re.search(r"(\w+RegisterWithRegistrar)\s*\(", path.read_text(encoding="utf-8"))[1]
        (work / f"{pkg}_plugin.def").write_text(
            f"LIBRARY {pkg}_plugin.dll\nEXPORTS\n  {symbol}\n", encoding="ascii", newline="\n")
    (work / "build.cmd").write_text(BUILD, encoding="ascii", newline="\r\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", type=Path, help="write offline build inputs to a new directory")
    args = parser.parse_args()
    target = args.prepare or Path("dsh_go-fixed.exe")
    if target.exists():
        parser.error(f"refusing to overwrite {target}")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "src"
        prepare(work, Path(tmp) / "download")
        if args.prepare:
            shutil.copytree(work, target, ignore=shutil.ignore_patterns(".git"))
            print(f"Run {target / 'build.cmd'} on Windows x64")
        else:
            subprocess.run(["cmd.exe", "/d", "/c", "build.cmd"], cwd=work, check=True)
            with (work / "dsh_go.exe").open("rb") as src, target.open("xb") as dest:
                shutil.copyfileobj(src, dest)
            print(f"Built {target.resolve()}")


if __name__ == "__main__":
    main()
