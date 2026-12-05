"""Small synthetic PE fixtures; no Windows program is executed."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch


_spec = importlib.util.spec_from_file_location(
    "windows_stage_pe_test_subject", Path(__file__).resolve().parents[1] / "pe.py"
)
assert _spec is not None and _spec.loader is not None
pe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pe)

_PE_OFFSET = 0x80
_OPTIONAL = _PE_OFFSET + 24
_DIRECTORIES = _OPTIONAL + 112
_SECTION_TABLE = _OPTIONAL + 240
_RAW = 0x400
_RVA = 0x1000
_NAME_OFFSET = 0x600


def _section(data: bytearray, offset: int, rva: int, raw: int) -> None:
    struct.pack_into(
        "<8sIIIIIIHHI", data, offset, b".rdata\0\0", 0x1000, rva, 0x1000,
        raw, 0, 0, 0, 0, 0x40000040,
    )


def _image(
    imports: tuple[str, ...] = (),
    delayed: tuple[str, ...] = (),
    *,
    dll: bool = False,
    machine: int = 0x8664,
    magic: int = 0x20B,
    image_base: int = 0x140000000,
    delay_va: bool = False,
) -> bytearray:
    data = bytearray(_RAW + 0x1000)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, _PE_OFFSET)
    data[_PE_OFFSET:_PE_OFFSET + 4] = b"PE\0\0"
    struct.pack_into(
        "<HHIIIHH", data, _PE_OFFSET + 4, machine, 1, 0, 0, 0, 240,
        0x22 | (0x2000 if dll else 0),
    )
    struct.pack_into("<H", data, _OPTIONAL, magic)
    struct.pack_into("<Q", data, _OPTIONAL + 24, image_base)
    struct.pack_into("<II", data, _OPTIONAL + 32, 0x1000, 0x200)
    struct.pack_into("<II", data, _OPTIONAL + 56, 0x2000, _RAW)
    struct.pack_into("<H", data, _OPTIONAL + 68, 2)
    struct.pack_into("<I", data, _OPTIONAL + 108, 16)
    _section(data, _SECTION_TABLE, _RVA, _RAW)
    name_offset = _NAME_OFFSET

    def name_rva(name: str) -> int:
        nonlocal name_offset
        encoded = name.encode("ascii") + b"\0"
        address = _RVA + name_offset
        data[_RAW + name_offset:_RAW + name_offset + len(encoded)] = encoded
        name_offset += len(encoded)
        return address

    if imports:
        struct.pack_into("<II", data, _DIRECTORIES + 8, _RVA, 20 * (len(imports) + 1))
        for index, name in enumerate(imports):
            struct.pack_into(
                "<IIIII", data, _RAW + 20 * index,
                _RVA + 0x400, 0, 0, name_rva(name), _RVA + 0x400,
            )
    if delayed:
        struct.pack_into(
            "<II", data, _DIRECTORIES + 13 * 8, _RVA + 0x200, 32 * (len(delayed) + 1)
        )
        bias = image_base if delay_va else 0
        for index, name in enumerate(delayed):
            struct.pack_into(
                "<IIIIIIII", data, _RAW + 0x200 + 32 * index,
                0 if delay_va else 1, name_rva(name) + bias,
                _RVA + 0x480 + bias, _RVA + 0x400 + bias, _RVA + 0x420 + bias,
                0, 0, 0,
            )
    return data


class PEClosureTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="Windows PE fixtures ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "stage with spaces"
        self.root.mkdir()

    def put(self, relative: str, **options) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        options.setdefault("dll", path.suffix.casefold() == ".dll")
        path.write_bytes(_image(**options))
        return path

    def stage(self, imports: tuple[str, ...] = ()) -> Path:
        return self.put("gxde-aios-desktop.exe", imports=imports)

    def test_valid_x64_normal_delay_and_casefolded_closure(self) -> None:
        executable = self.stage(("KERNEL32.DLL", "Vendor Runtime.dll"))
        runtime = self.put(
            "Vendor Runtime.dll", imports=("ucrtbase.dll",), delayed=("Delayed.dll",)
        )
        self.put("Delayed.dll", imports=("api-ms-win-crt-runtime-l1-1-0.dll",))
        self.put("plugins/platforms/qwindows.dll", imports=("VENDOR RUNTIME.DLL",))
        self.put("qml/QtQuick/quickplugin.dll", imports=("Vendor Runtime.dll",))
        self.assertEqual(pe.read_imports(executable), {"kernel32.dll", "vendor runtime.dll"})
        self.assertEqual(pe.read_imports(runtime), {"ucrtbase.dll", "delayed.dll"})
        report = pe.audit_pe(self.root)
        self.assertEqual(report["validation"], "static-import-validation")
        self.assertFalse(report["runtime_tested"])
        self.assertEqual(report["file_count"], 5)
        self.assertIn("qml/QtQuick/quickplugin.dll", report["files"])
        self.assertEqual(json.loads(json.dumps(report)), report)

    def test_native_arm64_closure_and_explicit_target(self) -> None:
        executable = self.put("gxde-aios-desktop.exe", machine=0xAA64, imports=("native.dll",))
        self.put("native.dll", machine=0xAA64, delayed=("kernel32.dll",))
        self.put("qml/Native/plugin.dll", machine=0xAA64, imports=("native.dll",))
        report = pe.audit_pe(self.root, "arm64")
        self.assertEqual(report["machine"], "ARM64")
        self.assertEqual({image["architecture"] for image in report["images"]}, {"arm64"})
        self.assertEqual(pe.read_imports(executable, "arm64"), {"native.dll"})
        with self.assertRaisesRegex(ValueError, "gxde-aios-desktop.exe.*expected x64.*arm64"):
            pe.audit_pe(self.root, "x64")

    def test_mixed_native_architectures_reject_plugin_by_name(self) -> None:
        for target, machine, other in (("x64", 0x8664, 0xAA64), ("arm64", 0xAA64, 0x8664)):
            with self.subTest(target=target):
                self.put("gxde-aios-desktop.exe", machine=machine)
                self.put("qml/Native/plugin.dll", machine=other)
                with self.assertRaisesRegex(ValueError, "plugin.dll.*expected " + target):
                    pe.audit_pe(self.root, target)

    def test_certificate_table_is_reported_without_claiming_signature_trust(self) -> None:
        path = self.stage()
        data = bytearray(path.read_bytes())
        struct.pack_into("<II", data, _DIRECTORIES + 4 * 8, len(data), 8)
        data.extend(struct.pack("<IHH", 8, 0x200, 2))
        path.write_bytes(data)
        report = pe.audit_pe(self.root)
        self.assertEqual(report["signing"]["certificateTableFiles"], [path.name])
        self.assertFalse(report["signing"]["authenticodeVerified"])
        data.pop()
        path.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "certificate table"):
            pe.audit_pe(self.root)

    def test_deleting_non_system_runtime_breaks_transitive_closure(self) -> None:
        self.stage(("first.dll",))
        self.put("first.dll", imports=("libstdc++-6.dll",))
        runtime = self.put("libstdc++-6.dll")
        self.assertEqual(pe.audit_pe(self.root)["file_count"], 3)
        runtime.unlink()
        with self.assertRaisesRegex(ValueError, r"first\.dll.*missing.*libstdc\+\+-6\.dll"):
            pe.audit_pe(self.root)

    def test_unreachable_qml_and_plugin_dependencies_are_checked(self) -> None:
        self.stage()
        for relative in ("plugins/platforms/qwindows.dll", "qml/QtQuick/quickplugin.dll"):
            with self.subTest(relative=relative):
                plugin = self.put(relative, delayed=("missing-runtime.dll",))
                with self.assertRaisesRegex(ValueError, r"missing staged dependency 'missing-runtime\.dll'"):
                    pe.audit_pe(self.root)
                plugin.unlink()

    def test_all_nested_native_files_require_supported_machine(self) -> None:
        self.stage()
        for relative in ("plugins/platforms/qwindows.dll", "qml/Tools/helper.EXE"):
            with self.subTest(relative=relative):
                binary = self.put(relative, machine=0x14C)
                with self.assertRaisesRegex(ValueError, "expected native x64 or arm64"):
                    pe.audit_pe(self.root)
                binary.unlink()

    def test_wrong_machine_and_optional_header_are_rejected(self) -> None:
        for options, message in (
            ({"machine": 0xA641}, "expected native x64 or arm64"),
            ({"magic": 0x10B}, "expected PE32\\+"),
        ):
            with self.subTest(options=options):
                path = self.put("wrong.dll", **options)
                with self.assertRaisesRegex(ValueError, message):
                    pe.read_imports(path)

    def test_required_root_executable_is_not_a_dll_or_nested_exe(self) -> None:
        nested = self.put("tools/gxde-aios-desktop.exe")
        with self.assertRaisesRegex(ValueError, "required root executable"):
            pe.audit_pe(self.root)
        nested.unlink()
        self.put("gxde-aios-desktop.exe", dll=True)
        with self.assertRaisesRegex(ValueError, "DLL characteristic"):
            pe.audit_pe(self.root)

    def test_case_insensitive_basename_collision_is_rejected(self) -> None:
        self.stage()
        self.put("runtime.dll")
        self.put("plugins/RUNTIME.DLL")
        with self.assertRaisesRegex(ValueError, "basename collision"):
            pe.audit_pe(self.root)

    def test_nested_dll_is_not_treated_as_a_recursive_loader_search_path(self) -> None:
        self.stage(("runtime.dll",))
        self.put("plugins/runtime.dll")
        with self.assertRaisesRegex(ValueError, "outside the stage root"):
            pe.audit_pe(self.root)

    def test_host_path_does_not_supply_missing_runtime(self) -> None:
        self.stage(("runtime.dll",))
        outside = self.root.parent / "developer machine"
        outside.mkdir()
        (outside / "runtime.dll").write_bytes(_image(dll=True))
        with patch.dict(os.environ, {"PATH": str(outside)}):
            with self.assertRaisesRegex(ValueError, r"missing staged dependency 'runtime\.dll'"):
                pe.audit_pe(self.root)

    def test_external_symlink_cannot_supply_runtime(self) -> None:
        self.stage(("runtime.dll",))
        outside = self.root.parent / "external.dll"
        outside.write_bytes(_image(dll=True))
        try:
            (self.root / "runtime.dll").symlink_to(outside)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"file symlinks are unavailable: {error}")
        with self.assertRaisesRegex(ValueError, "non-symlink"):
            pe.audit_pe(self.root)

    def test_system_allowlist_excludes_redistributables_and_optional_components(self) -> None:
        for name in (
            "KERNEL32.DLL", "msvcrt.dll", "ucrtbase.dll", "winspool.drv",
            "api-ms-win-crt-runtime-l1-1-0.dll", "ext-ms-win-ntuser-window-l1-1-0.dll",
        ):
            with self.subTest(system=name):
                self.assertTrue(pe.is_system_dll(name))
        for name in (
            "Qt6Core.dll", "libgcc_s_seh-1.dll", "libstdc++-6.dll", "libwinpthread-1.dll",
            "vcruntime140.dll", "msvcp140.dll", "msvcr120.dll", "ucrtbased.dll",
            "d3dcompiler_43.dll", "xinput1_3.dll", "mfplat.dll", "opengl32sw.dll",
            "api-ms-win-fake.dll", "api-ms-not-a-contract.dll", "C:\\Windows\\kernel32.dll",
        ):
            with self.subTest(non_system=name):
                self.assertFalse(pe.is_system_dll(name))

    def test_import_names_must_be_regular_windows_local_basenames(self) -> None:
        for name in (
            "../vendor.dll", "C:\\vendor.dll", "C:vendor.dll", "\\\\server\\vendor.dll",
            "vendor.dll.", "vendor.dll ", "NUL.dll", "vendor?.dll", "bad\x7f.dll",
        ):
            with self.subTest(name=name):
                binary = self.put("invalid.dll", imports=(name,))
                with self.assertRaisesRegex(ValueError, "Windows-local import name"):
                    pe.read_imports(binary)

    def test_legacy_delay_import_va_is_rebased_using_image_base(self) -> None:
        binary = self.put(
            "legacy.dll", delayed=("LegacyRuntime.dll",), image_base=0x10000000, delay_va=True
        )
        self.assertEqual(pe.read_imports(binary), {"legacyruntime.dll"})

    def test_delay_flags_and_unrepresentable_legacy_va_are_rejected(self) -> None:
        binary = self.root / "delay.dll"
        for attributes, message in ((2, "attributes"), (0, "below ImageBase")):
            with self.subTest(attributes=attributes):
                data = _image(delayed=("runtime.dll",), dll=True)
                struct.pack_into("<I", data, _RAW + 0x200, attributes)
                binary.write_bytes(data)
                with self.assertRaisesRegex(ValueError, message):
                    pe.read_imports(binary)

    def test_null_terminator_must_be_inside_declared_directory_size(self) -> None:
        binary = self.root / "unterminated.dll"
        for index, size, options in (
            (1, 20, {"imports": ("runtime.dll",)}),
            (13, 32, {"delayed": ("runtime.dll",)}),
        ):
            with self.subTest(directory=index):
                data = _image(dll=True, **options)
                struct.pack_into("<I", data, _DIRECTORIES + index * 8 + 4, size)
                binary.write_bytes(data)
                with self.assertRaisesRegex(ValueError, "no null descriptor"):
                    pe.read_imports(binary)

    def test_descriptors_and_names_can_be_in_headers(self) -> None:
        data = _image(imports=("runtime.dll",), dll=True)
        data[0x240:0x268] = data[_RAW:_RAW + 40]
        data[0x300:0x30C] = b"runtime.dll\0"
        struct.pack_into("<I", data, 0x240 + 12, 0x300)
        struct.pack_into("<II", data, _DIRECTORIES + 8, 0x240, 40)
        binary = self.root / "headers.dll"
        binary.write_bytes(data)
        self.assertEqual(pe.read_imports(binary), {"runtime.dll"})

    def test_directory_can_cross_sections_with_noncontiguous_file_offsets(self) -> None:
        binary = self.root / "cross-section.dll"
        for index, descriptor_offset, size, options in (
            (1, 0, 40, {"imports": ("runtime.dll",)}),
            (13, 0x200, 64, {"delayed": ("runtime.dll",)}),
        ):
            with self.subTest(directory=index):
                data = _image(dll=True, **options)
                descriptors = data[_RAW + descriptor_offset:_RAW + descriptor_offset + size]
                data.extend(b"\0" * (0x2800 - len(data)))
                struct.pack_into("<H", data, _PE_OFFSET + 6, 2)
                struct.pack_into("<I", data, _OPTIONAL + 56, 0x3000)
                _section(data, _SECTION_TABLE + 40, 0x2000, 0x1800)
                data[0x13F8:0x1400] = descriptors[:8]
                data[0x1800:0x1800 + size - 8] = descriptors[8:]
                struct.pack_into("<II", data, _DIRECTORIES + index * 8, 0x1FF8, size)
                binary.write_bytes(data)
                self.assertEqual(pe.read_imports(binary), {"runtime.dll"})

    def test_truncation_unmapped_rvas_and_unterminated_names_are_rejected(self) -> None:
        binary = self.root / "malformed.dll"
        fixtures = []
        data = _image(imports=("runtime.dll",), dll=True)
        fixtures.append((data[:-1], "raw data"))
        data = _image(imports=("runtime.dll",), dll=True)
        struct.pack_into("<I", data, _DIRECTORIES + 8, 0x3000)
        fixtures.append((data, "SizeOfImage"))
        data = _image(imports=("runtime.dll",), dll=True)
        struct.pack_into("<I", data, _RAW + 12, 0x800)
        fixtures.append((data, "not backed by file data"))
        data = _image(imports=("runtime.dll",), dll=True)
        data[_RAW + _NAME_OFFSET:_RAW + _NAME_OFFSET + 256] = b"a" * 256
        fixtures.append((data, "NUL terminator"))
        data = _image(dll=True)
        struct.pack_into("<I", data, _OPTIONAL + 108, 17)
        fixtures.append((data, "data directories exceed"))
        for data, message in fixtures:
            with self.subTest(message=message):
                binary.write_bytes(data)
                with self.assertRaisesRegex(ValueError, message):
                    pe.read_imports(binary)


if __name__ == "__main__":
    unittest.main()
