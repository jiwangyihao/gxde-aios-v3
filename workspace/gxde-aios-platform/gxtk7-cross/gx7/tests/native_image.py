# SPDX-License-Identifier: GPL-3.0-or-later
"""Read target and machine headers; do not load an SDK or inspect program code."""
import struct


def arch_name(value):
    value = value.strip().lower()
    return {"amd64": "x86_64", "x64": "x86_64", "aarch64": "arm64", "win32": "x86",
            "i386": "x86", "i486": "x86", "i586": "x86", "i686": "x86",
            "powerpc64le": "ppc64le", "powerpc64": "ppc64", "powerpc": "ppc",
            "armv7l": "arm", "armv6l": "arm"}.get(value, value)


def _at(stream, offset, length):
    stream.seek(offset)
    data = stream.read(length)
    if len(data) != length:
        raise ValueError("truncated image header")
    return data


# The standard System V ELF OSABI is also used by Linux. This identifies the
# ELF ABI family and CPU, not a distribution, libc version or linker closure.
_ELF_CPUS = {(3, 32): "x86", (62, 64): "x86_64", (40, 32): "arm", (183, 64): "arm64",
             (243, 32): "riscv32", (243, 64): "riscv64", (258, 64): "loongarch64",
             (8, 32): "mips", (8, 64): "mips64", (20, 32): "ppc", (21, 64): "ppc64",
             (22, 64): "s390x", (43, 64): "sparc64"}
_PE_CPUS = {0x14c: ("x86", 32), 0x8664: ("x86_64", 64), 0x1c4: ("arm", 32),
            0xaa64: ("arm64", 64), 0xa641: ("arm64ec", 64), 0xa64e: ("arm64x", 64)}
_MACH_THIN = {bytes.fromhex(k): v for k, v in {
    "cffaedfe": ("<", 64), "feedfacf": (">", 64),
    "cefaedfe": ("<", 32), "feedface": (">", 32)}.items()}
_MACH_FAT = {bytes.fromhex(k): v for k, v in {
    "cafebabe": (">", "IIIII"), "bebafeca": ("<", "IIIII"),
    "cafebabf": (">", "IIQQII"), "bfbafeca": ("<", "IIQQII")}.items()}


def _elf(stream, ident):
    bits = {1: 32, 2: 64}.get(ident[4]); order = {1: "<", 2: ">"}.get(ident[5])
    if not bits or not order or ident[6] != 1 or ident[7] not in (0, 3):
        raise ValueError("not a Linux/System V ELF image")
    kind, machine, version = struct.unpack(order + "HHI", _at(stream, 16, 8))
    arch = _ELF_CPUS.get((machine, bits))
    if kind != 3 or version != 1 or arch is None:
        raise ValueError(f"expected a shared ELF image with a supported CPU: type={kind}, machine={machine}, bits={bits}")
    if machine == 8 and order == "<": arch += "el"
    if machine == 21 and order == "<": arch += "le"
    return {"format": "ELF", "platform": "linux", "architectures": [arch], "bits": bits,
            "machine": machine, "osabi": ident[7]}


def _pe(stream, size):
    offset, = struct.unpack("<I", _at(stream, 60, 4))
    if offset < 64 or _at(stream, offset, 4) != b"PE\0\0":
        raise ValueError("invalid PE signature")
    machine, sections, _, _, _, optional, flags = struct.unpack("<HHIIIHH", _at(stream, offset + 4, 20))
    arch, bits = _PE_CPUS.get(machine, (None, 0))
    magic, = struct.unpack("<H", _at(stream, offset + 24, 2))
    if not arch or magic != {32: 0x10b, 64: 0x20b}.get(bits) or flags & 0x2002 != 0x2002:
        raise ValueError(f"expected a PE DLL with matching machine and bitness: machine={machine:#x}, magic={magic:#x}")
    if not sections or optional < (112 if bits == 64 else 96) or offset + 24 + optional + 40 * sections > size:
        raise ValueError("invalid PE optional header or section table")
    return {"format": "PE", "platform": "windows", "architectures": [arch], "bits": bits, "machine": machine}


def _mach_slice(stream, start, size):
    fmt = _MACH_THIN.get(_at(stream, start, 4))
    if fmt is None: raise ValueError("invalid Mach-O slice magic")
    order, bits = fmt
    header_size = 32 if bits == 64 else 28
    if size < header_size: raise ValueError("truncated Mach-O slice header")
    cpu, subtype, kind, count, length = struct.unpack(order + "5I", _at(stream, start + 4, 20))
    # arm64e and x86_64h must not masquerade as baseline arm64/x86_64.
    arch = {(0x01000007, 3): "x86_64", (0x01000007, 8): "x86_64h", (0x0100000c, 0): "arm64",
            (0x0100000c, 1): "arm64", (0x0100000c, 2): "arm64e"}.get((cpu, subtype & 0xffffff))
    if bits != 64 or not arch or kind not in (6, 8):
        raise ValueError(f"expected a supported Mach-O dylib or bundle: cpu={cpu:#x}, subtype={subtype:#x}, type={kind}")
    pos = start + header_size; end = pos + length
    if end > start + size or count > length // 8: raise ValueError("invalid Mach-O load command table")
    platforms = set()
    for _ in range(count):
        if pos + 8 > end: raise ValueError("incomplete Mach-O load command")
        cmd, length = struct.unpack(order + "II", _at(stream, pos, 8))
        if length < 8 or length % 8 or pos + length > end: raise ValueError("invalid Mach-O load command size")
        if cmd == 0x32:  # LC_BUILD_VERSION
            if length < 24: raise ValueError("incomplete LC_BUILD_VERSION")
            platform, _, _, tools = struct.unpack(order + "4I", _at(stream, pos + 8, 16))
            if 24 + 8 * tools > length: raise ValueError("truncated LC_BUILD_VERSION tool table")
            platforms.add(platform)
        elif cmd in (0x24, 0x25, 0x2f, 0x30):  # Pre-LC_BUILD_VERSION deployment targets.
            if length != 16: raise ValueError("invalid minimum OS version command")
            platforms.add({0x24: 1, 0x25: 2, 0x2f: 3, 0x30: 4}[cmd])
        pos += length
    if pos != end or platforms != {1}:
        raise ValueError(f"slice {arch} does not declare a macOS-only deployment target: {sorted(platforms)}")
    return cpu, subtype, arch, kind


def _mach(stream, magic, size):
    if magic in _MACH_THIN:
        slices = [_mach_slice(stream, 0, size)]
    else:
        order, fields = _MACH_FAT[magic]
        entry = struct.Struct(order + fields)
        count, = struct.unpack(order + "I", _at(stream, 4, 4))
        table_end = 8 + count * entry.size
        if not count or table_end > size: raise ValueError("invalid universal Mach-O architecture table")
        slices, spans = [], []
        for i in range(count):
            cpu, subtype, start, length, align, *_ = entry.unpack(_at(stream, 8 + i * entry.size, entry.size))
            if start < table_end or length < 32 or start + length > size or align > 63 or start % (1 << align):
                raise ValueError("invalid universal Mach-O slice bounds/alignment")
            item = _mach_slice(stream, start, length)
            if item[:2] != (cpu, subtype): raise ValueError("universal table and slice CPU disagree")
            slices.append(item); spans.append((start, start + length))
        spans.sort()
        if any(a[1] > b[0] for a, b in zip(spans, spans[1:])): raise ValueError("overlapping Mach-O slices")
    arches = sorted(s[2] for s in slices)
    kinds = {s[3] for s in slices}
    if len(arches) != len(set(arches)) or len(kinds) != 1: raise ValueError("duplicate architecture or mixed Mach-O file types")
    return {"format": "Mach-O", "platform": "macos", "architectures": arches, "magic": magic.hex(),
            "kind": "dylib" if kinds == {6} else "bundle"}


def binary_kind(path):
    with path.open("rb") as stream:
        size = stream.seek(0, 2)
        magic = _at(stream, 0, 4)
        if magic == b"\x7fELF": return _elf(stream, _at(stream, 0, 16))
        if magic[:2] == b"MZ": return _pe(stream, size)
        if magic in _MACH_THIN or magic in _MACH_FAT: return _mach(stream, magic, size)
        raise ValueError("unrecognized binary format")
