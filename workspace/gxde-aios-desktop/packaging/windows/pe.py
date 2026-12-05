"""Static native x64/arm64 PE32+ import validation for a relocatable Windows stage.

No target code is executed and no host search path is consulted. This validates
normal and delay-import DLL dependencies, not exports, dynamic LoadLibrary calls,
the compiler's build configuration, or behavior on a particular Windows install.
"""

from __future__ import annotations

import mmap
import os
from pathlib import Path
import re
import stat
import struct
from typing import NamedTuple


# Conservative built-in Windows 10/11 desktop libraries. In particular, msvcrt
# and ucrtbase are OS components; MSVC redistributables, MinGW, Qt, legacy DirectX
# redistributables and optional Media Foundation components are not assumed.
_SYSTEM_DLLS = frozenset({
    "advapi32.dll", "authz.dll", "avrt.dll", "bcrypt.dll", "bcryptprimitives.dll",
    "cabinet.dll", "cfgmgr32.dll", "clbcatq.dll", "combase.dll", "comctl32.dll",
    "comdlg32.dll", "credui.dll", "crypt32.dll", "cryptbase.dll", "cryptnet.dll",
    "cryptsp.dll", "cryptui.dll", "d2d1.dll", "d3d9.dll", "d3d11.dll", "d3d12.dll",
    "d3dcompiler_47.dll", "dbgcore.dll", "dbghelp.dll", "dcomp.dll", "dhcpcsvc.dll",
    "dhcpcsvc6.dll", "dnsapi.dll", "dsound.dll", "dwmapi.dll", "dwrite.dll",
    "dxgi.dll", "dxva2.dll", "faultrep.dll", "fwpuclnt.dll", "gdi32.dll",
    "gdi32full.dll", "glu32.dll", "hid.dll", "icmp.dll", "imagehlp.dll", "imm32.dll",
    "iphlpapi.dll", "kernel32.dll", "kernelbase.dll", "mpr.dll", "msasn1.dll",
    "msvcrt.dll", "ncrypt.dll", "netapi32.dll", "normaliz.dll", "nsi.dll",
    "ntdll.dll", "ole32.dll", "oleacc.dll", "oleaut32.dll", "opengl32.dll",
    "powrprof.dll", "profapi.dll", "propsys.dll", "psapi.dll", "rasapi32.dll",
    "rasman.dll", "rpcrt4.dll", "rsaenh.dll", "secur32.dll", "security.dll",
    "sensapi.dll", "setupapi.dll", "shcore.dll", "shell32.dll", "shlwapi.dll",
    "sspicli.dll", "ucrtbase.dll", "user32.dll", "userenv.dll", "usp10.dll",
    "uxtheme.dll", "version.dll", "win32u.dll", "windowscodecs.dll", "winhttp.dll",
    "wininet.dll", "winmm.dll", "winnsi.dll", "winspool.drv", "wintrust.dll",
    "wldap32.dll", "ws2_32.dll", "wsock32.dll", "wtsapi32.dll", "xinput1_4.dll",
})
_API_SET = re.compile(
    r"(?:api|ext)-ms-win-[a-z0-9]+(?:-[a-z0-9]+)*-l[0-9]+-[0-9]+-[0-9]+\.dll"
)
_RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", "nul", "conin$", "conout$"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)
_U16 = struct.Struct("<H")
_U32 = struct.Struct("<I")
_U64 = struct.Struct("<Q")
_COFF = struct.Struct("<HHIIIHH")
_DIRECTORY = struct.Struct("<II")
_SECTION = struct.Struct("<8sIIIIIIHHI")
_IMPORT = struct.Struct("<IIIII")
_DELAY_IMPORT = struct.Struct("<IIIIIIII")
_MAX_IMPORT_DESCRIPTORS = 4096
_MAX_DLL_NAME = 255
_REQUIRED_EXE = "gxde-aios-desktop.exe"
_MACHINES = {"x64": 0x8664, "arm64": 0xAA64}
_MACHINE_NAMES = {"x64": "AMD64", "arm64": "ARM64"}


def _windows_basename(name: str) -> str:
    if (
        not name
        or len(name) > _MAX_DLL_NAME
        or not name.isascii()
        or name[-1] in " ."
        or any(ord(char) < 32 or ord(char) == 127 or char in '<>:"/\\|?*' for char in name)
        or name.split(".", 1)[0].rstrip(" ").casefold() in _RESERVED_NAMES
    ):
        raise ValueError(f"invalid Windows-local import name {name!r}")
    return name.casefold()


def is_system_dll(name: str) -> bool:
    """Recognize built-in Windows DLLs/API-set contracts, not redistributables.

    API-set names are OS-resolved contracts. Their presence and exported symbols
    on an individual Windows installation are outside this static validation.
    Paths, device names and malformed API-set names are not system DLL names.
    """
    try:
        name = _windows_basename(name)
    except ValueError:
        return False
    return name in _SYSTEM_DLLS or _API_SET.fullmatch(name) is not None


class _ImageInfo(NamedTuple):
    imports: set[str]
    is_dll: bool
    subsystem: int
    architecture: str
    certificate_table: bool


class _PE:
    def __init__(self, data: mmap.mmap, path: Path, architecture: str | None):
        self.data = data
        self.path = path
        if len(data) < 64 or data[:2] != b"MZ":
            raise self.error("missing or truncated DOS header")
        pe_offset = self.file_fields(_U32, 0x3C, "DOS header")[0]
        if pe_offset < 64 or data[pe_offset:pe_offset + 4] != b"PE\0\0":
            raise self.error("missing or truncated PE signature")
        coff = self.file_fields(_COFF, pe_offset + 4, "COFF header")
        machine, section_count, _, _, _, optional_size, self.characteristics = coff
        if architecture is not None and architecture not in _MACHINES:
            raise self.error(f"unsupported target architecture {architecture!r}; expected x64 or arm64")
        self.architecture = next((name for name, value in _MACHINES.items() if value == machine), None)
        if self.architecture is None:
            raise self.error(f"expected native x64 or arm64 PE, found machine 0x{machine:04x}; hybrid/emulated images are not accepted")
        if architecture is not None and self.architecture != architecture:
            raise self.error(f"expected {architecture} ({_MACHINE_NAMES[architecture]}), found {self.architecture} machine 0x{machine:04x}")
        if not self.characteristics & 0x0002:
            raise self.error("PE is not marked as an executable image")
        if not 1 <= section_count <= 96:
            raise self.error("unsupported PE section count (expected 1 through 96)")
        optional = pe_offset + 24
        if optional_size < 112 or optional + optional_size > len(data):
            raise self.error("missing or truncated PE32+ optional header")
        if self.file_fields(_U16, optional, "optional header")[0] != 0x020B:
            raise self.error("expected PE32+ optional header")
        self.image_base = self.file_fields(_U64, optional + 24, "ImageBase")[0]
        self.image_size = self.file_fields(_U32, optional + 56, "SizeOfImage")[0]
        self.header_size = self.file_fields(_U32, optional + 60, "SizeOfHeaders")[0]
        self.subsystem = self.file_fields(_U16, optional + 68, "Subsystem")[0]
        directory_count = self.file_fields(_U32, optional + 108, "directory count")[0]
        if directory_count > (optional_size - 112) // _DIRECTORY.size:
            raise self.error("data directories exceed the optional header")
        self.directory_offset = optional + 112
        self.directory_count = directory_count
        section_table = optional + optional_size
        if not section_table + section_count * _SECTION.size <= self.header_size <= len(data):
            raise self.error("truncated or inconsistent PE headers/section table")
        if self.image_size < self.header_size:
            raise self.error("SizeOfImage does not contain the PE headers")

        self.sections: list[tuple[int, int, int, int]] = []
        self.readable_data: list[tuple[int, int, int]] = []
        self.executable_code: list[tuple[int, int, int]] = []
        for index in range(section_count):
            section = self.file_fields(_SECTION, section_table + index * _SECTION.size, "section")
            _, virtual_size, virtual_address, raw_size, raw_offset, *_ = section
            if raw_size and (raw_offset < self.header_size or raw_offset + raw_size > len(data)):
                raise self.error(f"section {index} has truncated or invalid raw data")
            mapped_size = max(virtual_size, raw_size)
            if not mapped_size:
                continue
            end = virtual_address + mapped_size
            if virtual_address < self.header_size or end > self.image_size:
                raise self.error(f"section {index} is outside SizeOfImage or overlaps headers")
            self.sections.append((virtual_address, end, raw_offset, raw_size))
            # RCC arrays must be resident initialized data, never certificates,
            # overlays, executable code or discardable debug sections.
            if raw_size and (section[-1] & 0x40000040) == 0x40000040 and not (section[-1] & 0x22000000):
                self.readable_data.append((raw_offset, raw_offset + min(raw_size, virtual_size or raw_size), virtual_address))
            if raw_size and section[-1] & 0x20000000:
                self.executable_code.append((raw_offset, raw_offset + min(raw_size, virtual_size or raw_size), virtual_address))
        self.sections.sort()
        for previous, current in zip(self.sections, self.sections[1:]):
            if current[0] < previous[1]:
                raise self.error("overlapping PE section RVAs are ambiguous")
        self.readable_data.sort()
        for previous, current in zip(self.readable_data, self.readable_data[1:]):
            if current[0] < previous[1]:
                raise self.error("overlapping initialized PE data ranges are ambiguous")

    def error(self, message: str) -> ValueError:
        return ValueError(f"{self.path}: {message}")

    def file_fields(self, layout: struct.Struct, offset: int, label: str) -> tuple:
        if offset < 0 or offset + layout.size > len(self.data):
            raise self.error(f"truncated {label}")
        return layout.unpack_from(self.data, offset)

    def mapped_chunk(self, rva: int, label: str) -> tuple[int, int]:
        if 0 <= rva < self.header_size:
            return rva, self.header_size - rva
        for start, end, raw_offset, raw_size in self.sections:
            if start <= rva < end:
                delta = rva - start
                if delta < raw_size:
                    return raw_offset + delta, raw_size - delta
                break
        raise self.error(f"{label} RVA 0x{rva:x} is not backed by file data")

    def check_span(self, rva: int, size: int, label: str) -> None:
        if rva <= 0 or size <= 0 or rva + size > self.image_size:
            raise self.error(f"{label} is outside SizeOfImage")
        while size:
            _, available = self.mapped_chunk(rva, label)
            count = min(size, available)
            rva += count
            size -= count

    def rva_fields(self, layout: struct.Struct, rva: int, label: str) -> tuple:
        offset, available = self.mapped_chunk(rva, label)
        if layout.size <= available:
            return layout.unpack_from(self.data, offset)
        # A descriptor may straddle adjacent virtual sections whose file offsets
        # are not adjacent. Only that uncommon case needs a temporary buffer.
        remaining = layout.size
        value = bytearray()
        while remaining:
            offset, available = self.mapped_chunk(rva, label)
            count = min(remaining, available)
            value.extend(self.data[offset:offset + count])
            rva += count
            remaining -= count
        return layout.unpack(value)

    def dll_name(self, rva: int) -> str:
        if not rva:
            raise self.error("import descriptor has a null DLL name")
        parts: list[bytes] = []
        remaining = _MAX_DLL_NAME + 1
        while remaining:
            offset, available = self.mapped_chunk(rva, "DLL name")
            count = min(remaining, available)
            terminator = self.data.find(b"\0", offset, offset + count)
            if terminator != -1:
                tail = self.data[offset:terminator]
                raw_name = b"".join((*parts, tail)) if parts else tail
                try:
                    return _windows_basename(raw_name.decode("ascii"))
                except (UnicodeDecodeError, ValueError) as error:
                    raise self.error(f"invalid import DLL name: {error}") from None
            parts.append(self.data[offset:offset + count])
            remaining -= count
            rva += count
        raise self.error("DLL name has no NUL terminator within 255 characters")

    def imports_from(self, index: int, delayed: bool) -> set[str]:
        if index >= self.directory_count:
            return set()
        label = "delay-import directory" if delayed else "import directory"
        rva, size = self.file_fields(
            _DIRECTORY, self.directory_offset + index * _DIRECTORY.size, label
        )
        if rva == 0 and size == 0:
            return set()
        layout = _DELAY_IMPORT if delayed else _IMPORT
        if not rva or size < layout.size:
            raise self.error(f"missing or truncated {label}")
        self.check_span(rva, size, label)
        imports: set[str] = set()
        for descriptor_index in range(min(size // layout.size, _MAX_IMPORT_DESCRIPTORS + 1)):
            fields = self.rva_fields(layout, rva + descriptor_index * layout.size, label)
            if not any(fields):
                return imports
            if descriptor_index == _MAX_IMPORT_DESCRIPTORS:
                raise self.error(f"{label} exceeds {_MAX_IMPORT_DESCRIPTORS} descriptors")
            if delayed:
                attributes, name = fields[:2]
                if attributes & ~1:
                    raise self.error("unsupported delay-import descriptor attributes")
                if not attributes & 1:
                    # Legacy descriptors store 32-bit VAs, not RVAs. They are
                    # representable for PE32+ only with a sufficiently low base.
                    if name < self.image_base:
                        raise self.error("delay-import name VA is below ImageBase")
                    name -= self.image_base
            else:
                name = fields[3]
            imports.add(self.dll_name(name))
        raise self.error(f"{label} has no null descriptor within its declared size")

    def certificate_table(self) -> bool:
        # Security directory uses file offsets, not RVAs. Presence is NOT an
        # Authenticode verification or a trust/timestamp/revocation decision.
        if self.directory_count <= 4:
            return False
        offset, size = self.file_fields(_DIRECTORY, self.directory_offset + 4 * 8, "security directory")
        if not offset and not size:
            return False
        if offset % 8 or offset < self.header_size or size < 8 or offset + size > len(self.data):
            raise self.error("truncated or invalid certificate table")
        end = offset + size
        while offset < end:
            length = self.file_fields(_U32, offset, "WIN_CERTIFICATE")[0]
            if length < 8 or offset + length > end:
                raise self.error("invalid WIN_CERTIFICATE length")
            offset += (length + 7) & ~7
        if offset != end:
            raise self.error("invalid certificate table alignment")
        return True


def _read_image(path: Path, architecture: str | None = None) -> _ImageInfo:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"{path}: expected a regular PE file")
    if info.st_size < 64:
        raise ValueError(f"{path}: missing or truncated DOS header")
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        image = _PE(data, path, architecture)
        imports = image.imports_from(1, delayed=False)
        imports.update(image.imports_from(13, delayed=True))
        return _ImageInfo(imports, bool(image.characteristics & 0x2000), image.subsystem,
                          image.architecture, image.certificate_table())


def read_imports(path: Path, architecture: str | None = None) -> set[str]:
    """Return casefolded basenames from direct normal and delay imports.

    The input must be a native x64 or arm64 PE32+ image, matching architecture if
    supplied. Malformed, truncated, unsupported images or non-local names raise ValueError; filesystem
    failures raise OSError. RVA mapping includes headers and raw section padding,
    but import data cannot refer to unmapped or uninitialized virtual bytes.
    """
    return _read_image(path, architecture).imports


def _is_link(info: os.stat_result) -> bool:
    # Python 3.10's is_symlink does not identify Windows directory junctions.
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _walk_error(error: OSError) -> None:
    raise error


def audit_pe(root: Path, architecture: str | None = None) -> dict:
    """Validate the stage's complete static PE import graph without executing it.

    Every EXE/DLL under root is inspected, including otherwise unreachable QML
    and plugin images. Non-system dependencies must be flat, root-local files:
    recursive basename discovery is not a Windows loader search path. Native
    basename collisions and symlinks/reparse points are rejected. The returned
    JSON-serializable summary includes per-image imports and certificate-table
    presence (not signature verification). An omitted architecture is taken from
    the entry executable; every other image must match. No QML/qt.conf policy is imposed.
    """
    info = root.lstat()
    if _is_link(info) or not stat.S_ISDIR(info.st_mode):
        raise ValueError(f"{root}: expected a regular, non-symlink stage directory")
    binaries: dict[str, Path] = {}
    for directory, directories, files in os.walk(root, followlinks=False, onerror=_walk_error):
        directories.sort(key=str.casefold)
        parent = Path(directory)
        for name in directories:
            child = parent / name
            if _is_link(child.lstat()):
                raise ValueError(f"{child}: staged directories cannot be symlinks/reparse points")
        for name in sorted(files, key=str.casefold):
            path = parent / name
            if path.suffix.casefold() not in {".exe", ".dll"}:
                continue
            info = path.lstat()
            if _is_link(info) or not stat.S_ISREG(info.st_mode):
                raise ValueError(f"{path}: staged PE files must be regular, non-symlink files")
            basename = _windows_basename(name)
            if basename in binaries:
                first = binaries[basename].relative_to(root).as_posix()
                second = path.relative_to(root).as_posix()
                raise ValueError(f"native basename collision: {first!r} and {second!r}")
            binaries[basename] = path
    executable = binaries.get(_REQUIRED_EXE)
    if executable is None or executable.parent != root:
        raise ValueError(f"{root}: required root executable {_REQUIRED_EXE!r} is missing")
    entry_image = _read_image(executable, architecture)
    architecture = entry_image.architecture

    system_dlls: set[str] = set()
    import_count = 0
    files = []
    images = []
    for path in sorted(binaries.values(), key=lambda value: value.relative_to(root).as_posix().casefold()):
        relative = path.relative_to(root).as_posix()
        image = entry_image if path == executable else _read_image(path, architecture)
        expected_dll = path.suffix.casefold() == ".dll"
        if image.is_dll != expected_dll:
            raise ValueError(f"{relative}: PE DLL characteristic disagrees with filename extension")
        if not expected_dll and image.subsystem not in {2, 3}:
            raise ValueError(f"{relative}: expected a Windows GUI or console executable")
        for dependency in sorted(image.imports):
            if is_system_dll(dependency):
                system_dlls.add(dependency)
                continue
            target = binaries.get(dependency)
            if target is None:
                raise ValueError(f"{relative}: missing staged dependency {dependency!r}")
            if target.parent != root:
                location = target.relative_to(root).as_posix()
                raise ValueError(
                    f"{relative}: dependency {dependency!r} is only present outside the stage root "
                    f"at {location!r}; recursive DLL search is not permitted"
                )
        import_count += len(image.imports)
        files.append(relative)
        images.append({"path": relative, "architecture": image.architecture,
                       "imports": sorted(image.imports), "certificateTablePresent": image.certificate_table})
    return {
        "validation": "static-import-validation",
        "runtime_tested": False,
        "pe_format": "PE32+",
        "machine": _MACHINE_NAMES[architecture],
        "architecture": architecture,
        "file_count": len(files),
        "import_count": import_count,
        "files": files,
        "system_dlls": sorted(system_dlls),
        "images": images,
        "signing": {"authenticodeVerified": False, "dependencies": files,
                    "certificateTableFiles": [image["path"] for image in images if image["certificateTablePresent"]],
                    "limits": "No certificate-chain, publisher, timestamp, revocation or catalog-signature verification; no files are signed."},
    }
