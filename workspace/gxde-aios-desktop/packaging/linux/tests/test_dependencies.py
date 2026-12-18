#!/usr/bin/env python3
"""Focused packaging failures; fixtures never execute a staged binary."""

import importlib.util
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


_SPEC = importlib.util.spec_from_file_location(
    "linux_deb_dependencies", Path(__file__).resolve().parents[1] / "dependencies.py",
)
dependencies = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(dependencies)


def write_elf(path, *, machine=62, bits=64, encoding=1, flags=0):
    size = 64 if bits == 64 else 52
    header = bytearray(size)
    header[:7] = b"\x7fELF" + bytes((2 if bits == 64 else 1, encoding, 1))
    order = "<" if encoding == 1 else ">"
    struct.pack_into(order + "HHI", header, 16, 3, machine, 1)
    struct.pack_into(order + "IH", header, 48 if bits == 64 else 36, flags, size)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header)
    return path


def package_line(*, name="libqt6core6t64", version="6.10.2+dfsg-7", arch="amd64", status="install ok installed", provides=""):
    return "\t".join((
        name, f"{name}:{arch}", version, arch, status, "qt6-base", "6.10.2+dfsg-7", provides, "no", "",
    )) + "\n"


def ownership_snapshot(owners, essential=()):
    """A package database fixture; missing lookup entries behave like dpkg-query."""
    def run(argv, **_kwargs):
        if argv[:2] == ["dpkg-query", "--search"]:
            missing = [path for path in argv[2:] if path not in owners]
            stdout = "".join(f"{owners[path]}: {path}\n" for path in argv[2:] if path in owners)
            return subprocess.CompletedProcess(argv, int(bool(missing)), stdout, "Unowned: " + ", ".join(missing))
        if argv[:2] == ["dpkg-query", "--show"]:
            if argv[2] == "--showformat=${binary:Package}\t${Essential}\n":
                stdout = "".join(f"{owner}\t{'yes' if owner in essential else 'no'}\n" for owner in argv[3:])
                return subprocess.CompletedProcess(argv, 0, stdout, "")
            stdout = "".join("\t".join((
                owner.split(":")[0], owner, "1.0", "amd64", "install ok installed",
                "fixture-runtime", "1.0", "", "yes" if owner in essential else "no", "",
            )) + "\n" for owner in argv[3:])
            return subprocess.CompletedProcess(argv, 0, stdout, "")
        raise AssertionError(f"Unexpected metadata command: {argv!r}")
    return SimpleNamespace(run=run)


class ElfArchitectureTests(unittest.TestCase):
    def test_machine_class_and_byte_order_determine_debian_architecture(self):
        cases = (
            (62, 64, 1, 0, "amd64"),
            (183, 64, 1, 0, "arm64"),
            (3, 32, 1, 0, "i386"),
            (22, 64, 2, 0, "s390x"),
            (40, 32, 1, 0x05000400, "armhf"),
            (40, 32, 1, 0x05000200, "armel"),
        )
        with tempfile.TemporaryDirectory() as directory:
            for machine, bits, encoding, flags, expected in cases:
                with self.subTest(architecture=expected):
                    path = write_elf(Path(directory) / "executable", machine=machine, bits=bits, encoding=encoding, flags=flags)
                    result = dependencies.inspect_elf(path)
                    self.assertEqual(result["architecture"], expected)
                    self.assertEqual(result["elf_class"], bits)

    def test_x32_is_not_mislabeled_as_amd64(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write_elf(Path(directory) / "executable", machine=62, bits=32)
            with self.assertRaisesRegex(dependencies.DependencyError, "Unsupported or ambiguous"):
                dependencies.inspect_elf(path)

    def test_arm_without_float_abi_evidence_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write_elf(Path(directory) / "executable", machine=40, bits=32, flags=0x05000000)
            with self.assertRaisesRegex(dependencies.DependencyError, "ambiguous"):
                dependencies.inspect_elf(path)

    def test_truncated_header_cannot_label_a_package(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "executable"
            path.write_bytes(b"\x7fELF\x02\x01\x01" + bytes(12))
            with self.assertRaisesRegex(dependencies.DependencyError, "Truncated"):
                dependencies.inspect_elf(path)


class AnalyzePreconditionTests(unittest.TestCase):
    def analyze_fixture(self, *, machine=62, native="amd64", qt="6.10.2", helper_machine=None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage = root / "stage"
            write_elf(stage / "usr/bin/gxde-aios-desktop", machine=machine)
            write_elf(stage / "usr/bin/gxde-computer-use",
                      machine=machine if helper_machine is None else helper_machine)
            source = root / "qml"
            source.mkdir()

            def metadata(_commands, argv, **_kwargs):
                if list(argv) == ["dpkg", "--print-architecture"]:
                    text = native + "\n"
                elif list(argv) == ["/usr/bin/qtpaths6", "--query"]:
                    text = "QT_VERSION:" + qt + "\nQT_SYSROOT:\n"
                else:
                    raise AssertionError(f"Unexpected command after rejected package precondition: {argv!r}")
                return subprocess.CompletedProcess(argv, 0, text, "")

            with patch.dict(dependencies.os.environ, {}, clear=True), \
                    patch.object(dependencies.shutil, "which", return_value="/usr/bin/qtpaths6"), \
                    patch.object(dependencies._Commands, "run", metadata):
                return dependencies.analyze(stage, source, root / "work")

    def test_too_old_qt_fails_before_package_creation(self):
        with self.assertRaisesRegex(dependencies.DependencyError, r"Qt >= 6\.8\.2.*6\.8\.1"):
            self.analyze_fixture(qt="6.8.1")
        dependencies._require_qt_version("6.8.2")

    def test_qt5_and_unknown_qt_versions_are_not_accepted(self):
        for version in ("5.15.18", "unknown", "6.10", "6.10.0-preview"):
            with self.subTest(version=version), self.assertRaises(dependencies.DependencyError):
                self.analyze_fixture(qt=version)

    def test_foreign_staged_elf_cannot_use_native_dependency_metadata(self):
        with self.assertRaisesRegex(dependencies.DependencyError, "arm64/DYN; native architecture is amd64"):
            self.analyze_fixture(machine=183)

    def test_native_architecture_is_not_assumed_to_be_amd64(self):
        with self.assertRaisesRegex(dependencies.DependencyError, "amd64/DYN; native architecture is arm64"):
            self.analyze_fixture(native="arm64")

    def test_native_helper_is_in_full_elf_architecture_collection(self):
        with self.assertRaisesRegex(dependencies.DependencyError,
                                    r"gxde-computer-use.*arm64/DYN; native architecture is amd64"):
            self.analyze_fixture(helper_machine=183)

    def test_managed_host_foreign_elf_is_still_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage = root / "stage"
            write_elf(stage / "usr/bin/gxde-aios-desktop", machine=62)
            write_elf(stage / "usr/bin/gxde-computer-use", machine=62)
            write_elf(stage / "usr/libexec/gxde-aios/host/node_modules/foreign/addon.node", machine=183)
            source = root / "qml"
            source.mkdir()
            with patch.dict(dependencies.os.environ, {}, clear=True), \
                    patch.object(dependencies._Commands, "run",
                                 return_value=subprocess.CompletedProcess(["dpkg"], 0, "amd64\n", "")):
                with self.assertRaisesRegex(dependencies.DependencyError, "arm64/DYN; native architecture is amd64"):
                    dependencies.analyze(stage, source, root / "work")


class DependencyEvidenceTests(unittest.TestCase):
    def test_unowned_file_is_not_silently_omitted(self):
        with self.assertRaisesRegex(dependencies.DependencyError, "Unowned.*libmissing"):
            dependencies._parse_owners("", {"/usr/lib/libmissing.so.1"})

    def test_diversion_or_multiple_owner_evidence_is_rejected(self):
        path = "/usr/lib/libexample.so.1"
        outputs = (
            f"diversion by private-override from: {path}\n",
            f"package-one: {path}\npackage-two: {path}\n",
            f"package-one, package-two: {path}\n",
        )
        for output in outputs:
            with self.subTest(output=output), self.assertRaises(dependencies.DependencyError):
                dependencies._parse_owners(output, {path})

    def test_private_existing_library_is_not_an_installable_system_dependency(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write_elf(Path(directory) / "libprivate.so.1")
            with self.assertRaisesRegex(dependencies.DependencyError, "Private/non-system dependency"):
                dependencies._native_file(path)

    def test_unowned_runtime_plugin_alias_to_owned_native_elf_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = write_elf(root / "libQt6Core.so.6.10.2")
            alias = root / "platforms/libqxcb.so"
            alias.parent.mkdir()
            alias.symlink_to(target)
            packages = dependencies._Packages(ownership_snapshot({str(target): "qt-runtime:amd64"}), "amd64")
            # Only relocate the system-directory boundary into the fixture. The
            # symlink traversal and missing dpkg ownership remain real inputs.
            with patch.object(dependencies, "_native_file", side_effect=lambda path: Path(path).resolve(strict=True)):
                with self.assertRaisesRegex(dependencies.DependencyError, "Unowned.*libqxcb.so"):
                    packages.add([alias])

    def test_unowned_intermediate_alias_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = write_elf(root / "libQt6Core.so.6.10.2")
            intermediate = root / "libintermediate.so"
            intermediate.symlink_to(target)
            alias = root / "libqxcb.so"
            alias.symlink_to(intermediate)
            packages = dependencies._Packages(ownership_snapshot({
                str(target): "qt-runtime:amd64", str(alias): "platform-alias:amd64",
            }), "amd64")
            with patch.object(dependencies, "_native_file", side_effect=lambda path: Path(path).resolve(strict=True)):
                with self.assertRaisesRegex(dependencies.DependencyError, "Unowned.*libintermediate.so"):
                    packages.add([alias])

    def test_separate_alias_package_is_required_in_depends(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = write_elf(root / "libQt6Core.so.6.10.2")
            alias = root / "libqxcb.so"
            alias.symlink_to(target)
            commands = ownership_snapshot({str(target): "qt-runtime:amd64", str(alias): "platform-alias:amd64"})
            packages = dependencies._Packages(commands, "amd64")
            with patch.object(dependencies, "_native_file", side_effect=lambda path: Path(path).resolve(strict=True)):
                packages.add([alias])
            expression, _ = dependencies._merge_depends([
                ("qt-runtime (>= 1.0)", {"kind": "resolved-library"}), *packages.alias_dependencies(),
            ], commands)
            self.assertIn("platform-alias (>= 1.0)", expression)
            self.assertEqual(packages.evidence(alias)["lookup_chain"][0]["owner"], "platform-alias:amd64")

    def test_shared_directory_alias_uses_its_essential_filesystem_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = write_elf(root / "usr/lib/libQt6Core.so.6.10.2")
            alias = root / "lib"
            alias.symlink_to(root / "usr/lib", target_is_directory=True)
            commands = ownership_snapshot({
                str(target): "qt-runtime:amd64",
                str(alias): "filesystem-base:amd64, unrelated-package:amd64",
            }, essential={"filesystem-base:amd64"})
            packages = dependencies._Packages(commands, "amd64")
            with patch.object(dependencies, "_native_file", side_effect=lambda path: Path(path).resolve(strict=True)):
                packages.add([alias / target.name])
            expression, _ = dependencies._merge_depends([
                ("qt-runtime (>= 1.0)", {"kind": "resolved-library"}), *packages.alias_dependencies(),
            ], commands)
            self.assertIn("filesystem-base", expression)
            self.assertNotIn("filesystem-base (>= 1.0)", expression)
            self.assertNotIn("unrelated-package", expression)
    def test_foreign_or_unconfigured_qml_owner_is_rejected(self):
        for metadata in (
            package_line(arch="arm64"),
            package_line(status="install ok unpacked"),
            package_line(status="deinstall ok config-files"),
        ):
            with self.subTest(metadata=metadata), self.assertRaises(dependencies.DependencyError):
                dependencies._parse_packages(metadata, "amd64")

    def test_malformed_version_cannot_inject_control_fields(self):
        metadata = package_line(version="6.10.2\nDepends: unrelated-package")
        with self.assertRaisesRegex(dependencies.DependencyError, "Malformed dpkg"):
            dependencies._parse_packages(metadata, "amd64")

    def test_malformed_depends_is_not_emitted_in_control(self):
        for expression in (
            "", "${shlibs:Depends}", "libc6 (>=)", "libc6 (=> 2.42)",
            "libc6,", "libc6 |", "libc6 [amd64]", "libc6\nConflicts: desktop",
        ):
            with self.subTest(expression=expression), self.assertRaises(dependencies.DependencyError):
                dependencies._parse_depends(expression)

    def test_unknown_dependency_has_no_file_backed_explanation(self):
        records = dependencies._parse_packages(package_line(), "amd64")
        packages = SimpleNamespace(
            records=records, architecture="amd64",
            files={"/usr/lib/libQt6Core.so.6.10.2": "libqt6core6t64:amd64"},
        )
        with self.assertRaisesRegex(dependencies.DependencyError, "no resolved file/package evidence.*libunknown"):
            dependencies._dependency_reason(dependencies._parse_depends("libunknown (>= 1.0)")[0], packages)

    def test_qt_private_abi_is_backed_by_the_real_library_provider(self):
        records = dependencies._parse_packages(
            package_line(provides="qt6-base-private-abi (= 6.10.2)"), "amd64",
        )
        packages = SimpleNamespace(
            records=records, architecture="amd64",
            files={"/usr/lib/libQt6Core.so.6.10.2": "libqt6core6t64:amd64"},
        )
        reason = dependencies._dependency_reason(
            dependencies._parse_depends("qt6-base-private-abi (= 6.10.2)")[0], packages,
        )
        self.assertEqual(reason["owners"], ["libqt6core6t64:amd64"])
        self.assertEqual(reason["files"], ["/usr/lib/libQt6Core.so.6.10.2"])

    def test_successful_shlibdeps_with_missing_needed_library_is_rejected(self):
        path = "/stage/usr/bin/gxde-aios-desktop"
        stderr = f"dpkg-shlibdeps: debug: >> Scanning {path} (for Depends field)\n"
        with self.assertRaisesRegex(dependencies.DependencyError, "Unresolved ELF dependencies.*libprivate"):
            dependencies._resolved_libraries(stderr, {path: {"needed": ["libprivate.so"]}})

    def test_shlibdeps_private_library_skip_is_fatal(self):
        path = "/stage/usr/bin/gxde-aios-desktop"
        stderr = (
            f"dpkg-shlibdeps: debug: >> Scanning {path} (for Depends field)\n"
            "dpkg-shlibdeps: debug: Skipping shlibs+objdump info for private library /usr/lib/libprivate.so\n"
        )
        with self.assertRaisesRegex(dependencies.DependencyError, "Private library lacks"):
            dependencies._resolved_libraries(stderr, {path: {"needed": ["libprivate.so"]}})

    def test_qt_minimum_cannot_be_weakened_by_symbol_baseline(self):
        with patch.dict(dependencies.os.environ, {}, clear=True):
            expression, _ = dependencies._merge_depends([
                ("libqt6core6t64 (>= 6.4.2)", {"kind": "symbols"}),
                ("libqt6core6t64 (>= 6.10.0)", {"kind": "desktop-minimum"}),
                ("qt6-base-private-abi (= 6.10.2)", {"kind": "private-abi"}),
            ], dependencies._Commands())
        self.assertEqual(
            expression,
            "libqt6core6t64 (>= 6.10.0), qt6-base-private-abi (= 6.10.2)",
        )

    def test_staged_origin_is_interpreted_at_the_installed_location(self):
        commands = SimpleNamespace(run=lambda argv: SimpleNamespace(stdout=(
            " 0x1 (NEEDED) Shared library: [libc.so.6]\n"
            " 0x1d (RUNPATH) Library runpath: [$ORIGIN]\n"
        )))
        result = dependencies._dynamic(
            Path("/private-stage/usr/bin/gxde-aios-desktop"), commands,
            Path("/usr/bin/gxde-aios-desktop"),
        )
        self.assertEqual(result["needed"], ["libc.so.6"])
        self.assertEqual(result["search_paths"], [{
            "tag": "RUNPATH", "value": "$ORIGIN", "directory": "/usr/bin",
        }])

    def test_staged_origin_does_not_admit_private_runtime_paths(self):
        for value in ("$ORIGIN/../../tmp", "/private-stage/usr/bin"):
            commands = SimpleNamespace(run=lambda argv: SimpleNamespace(stdout=(
                " 0x1 (NEEDED) Shared library: [libc.so.6]\n"
                f" 0x1d (RUNPATH) Library runpath: [{value}]\n"
            )))
            with self.subTest(value=value), self.assertRaisesRegex(dependencies.DependencyError, "Private ELF RUNPATH"):
                dependencies._dynamic(
                    Path("/private-stage/usr/bin/gxde-aios-desktop"), commands,
                    Path("/usr/bin/gxde-aios-desktop"),
                )

    def test_demucs_origin_is_confined_to_its_verified_library_root(self):
        root = Path('/private-stage/usr/libexec/gxde-aios/portal-media/demucs/python')
        library = root / 'numpy/_core/extension.so'
        for value in ('$ORIGIN/../../numpy.libs', '$ORIGIN', '${ORIGIN}/..', '/usr/lib', '/lib/intel64'):
            commands = SimpleNamespace(run=lambda argv: SimpleNamespace(stdout=(
                ' 0x1 (NEEDED) Shared library: [libc.so.6]\n'
                f' 0x1d (RUNPATH) Library runpath: [{value}]\n')))
            self.assertEqual(dependencies._host_elf_needed(library, commands, bundle_root=root), ['libc.so.6'])
        for value in ('$ORIGIN/../../..', '/tmp', '$LIB', '$ORIGIN/../../../tmp'):
            commands = SimpleNamespace(run=lambda argv: SimpleNamespace(stdout=(
                ' 0x1 (NEEDED) Shared library: [libc.so.6]\n'
                f' 0x1d (RUNPATH) Library runpath: [{value}]\n')))
            with self.subTest(value=value), self.assertRaisesRegex(dependencies.DependencyError, 'escapes'):
                dependencies._host_elf_needed(library, commands, bundle_root=root)

    def test_shlibdeps_accepts_verbose_records_in_stdout(self):
        expression = "libc6 (>= 2.38), libstdc++6 (>= 12)"
        for debug in ("", "dpkg-shlibdeps: debug: >> Scanning /stage/usr/bin/app (for Depends field)\n"):
            with self.subTest(debug=bool(debug)):
                self.assertEqual(dependencies._shlibdeps_depends(debug + "shlibs:Depends=" + expression + "\n"), expression)

    def test_shlibdeps_requires_one_unambiguous_dependency_field(self):
        for output in ("", "shlibs:Depends=libc6\nshlibs:Depends=libunknown\n", "unexpected\nshlibs:Depends=libc6\n"):
            with self.subTest(output=output), self.assertRaises(dependencies.DependencyError):
                dependencies._shlibdeps_depends(output)


class GenuineToolkitTests(unittest.TestCase):
    def record(self, name):
        source, minimum = dependencies.GXTK7_REQUIREMENTS[name]
        return {"package": name, "binary_package": name + ":amd64", "source": source,
                "source_version": minimum, "version": minimum}

    def test_qualified_selector_accepts_the_non_multiarch_canonical_name(self):
        name = "libgxde-bernese-qt6-0"
        row = "\t".join((name, name, "1.0.3-gxde6", "amd64", "install ok installed",
                         "gxde-bernese", "1.0.3-gxde6", "", "no", "")) + "\n"
        commands = SimpleNamespace(run=lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, row, ""))
        packages = dependencies._Packages(commands, "amd64")
        self.assertEqual(packages.named(name)["binary_package"], name)
        self.assertEqual(set(packages.records), {name})

    def test_qualified_selector_cannot_accept_an_unrelated_package_record(self):
        row = "\t".join(("unrelated", "unrelated", "1.0", "amd64", "install ok installed",
                         "unrelated", "1.0", "", "no", "")) + "\n"
        commands = SimpleNamespace(run=lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, row, ""))
        with self.assertRaisesRegex(dependencies.DependencyError, "Missing or unexpected"):
            dependencies._Packages(commands, "amd64").named("libgxde-bernese-qt6-0")


    def test_alias_name_or_wrong_source_cannot_claim_genuine_ownership(self):
        name = "qml6-module-qtquick-controls-gxde"
        for field, value in (("package", "qtquick-controls-gxde"), ("source", "unrelated-style")):
            record = self.record(name)
            record[field] = value
            with self.subTest(field=field), self.assertRaisesRegex(dependencies.DependencyError, "must be owned"):
                dependencies._require_gxtk7_record(SimpleNamespace(), record, name)

    def test_cmake_api_version_does_not_replace_debian_runtime_version(self):
        packages = SimpleNamespace(commands=dependencies._Commands())
        record = self.record("libgxde-bernese-qt6-0")
        record["version"] = "0.1.1"
        with self.assertRaisesRegex(dependencies.DependencyError, "libgxde-bernese-qt6-0 >= 1.0.3-gxde6"):
            dependencies._require_gxtk7_record(packages, record, "libgxde-bernese-qt6-0")

    def test_named_module_without_native_plugin_or_backing_dependency_is_rejected(self):
        module = {"name": "QtQuick.Controls.Gxde", "plugins": []}
        with self.assertRaisesRegex(dependencies.DependencyError, "native QML plugin"):
            dependencies._gxtk7_runtime(SimpleNamespace(), {"modules": [module]}, {})
        module["plugins"] = ["/usr/lib/qt6/qml/QtQuick/Controls/Gxde/libplugin.so"]
        with self.assertRaisesRegex(dependencies.DependencyError, "backing-library dependency"):
            dependencies._gxtk7_runtime(SimpleNamespace(), {"modules": [module]}, {
                module["plugins"][0]: {"needed": ["libQt6Qml.so.6"]},
            })


class QmlEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.imports = self.root / "system-qml"
        self.entries = []
        for name in ("QtQuick.Controls.Gxde", "QtQuick.Controls.Basic", "QtQuick.Controls.impl", "QtQuick.Shapes"):
            path = self.imports.joinpath(*name.split("."))
            path.mkdir(parents=True)
            (path / "qmldir").write_text(f"module {name}\n", encoding="utf-8")
            self.entries.append({"name": name, "type": "module", "path": str(path)})

    def inventory(self, direct=None):
        return dependencies._qml_inventory(json.dumps(self.entries), self.source, self.imports, direct or {})

    def optional_style(self):
        name = "QtQuick.Controls.Windows"
        qmldir = self.imports / "QtQuick/Controls/Basic/qmldir"
        qmldir.write_text(f"module QtQuick.Controls.Basic\noptional import {name} auto\n", encoding="utf-8")
        self.entries.append({"name": name, "type": "module"})
        return name

    def test_absent_foreign_platform_style_requires_optional_qmldir_evidence(self):
        name = self.optional_style()
        result = self.inventory()
        self.assertEqual(result["optional_unavailable"][0]["name"], name)
        self.assertEqual(result["optional_unavailable"][0]["optional_declarations"][0]["line"], 2)

    def test_direct_import_cannot_hide_behind_optional_style_declaration(self):
        name = self.optional_style()
        with self.assertRaisesRegex(dependencies.DependencyError, "Unresolved required/unknown.*Windows"):
            self.inventory({name: [{"file": "Main.qml", "line": 1}]})

    def test_unknown_unresolved_module_is_not_treated_as_embedded(self):
        self.entries.append({"name": "Vendor.Secret", "type": "module"})
        with self.assertRaisesRegex(dependencies.DependencyError, "Unresolved required/unknown.*Vendor.Secret"):
            self.inventory()

    def test_basic_only_does_not_replace_the_genuine_gxde_module(self):
        self.entries = [entry for entry in self.entries if entry["name"] != "QtQuick.Controls.Gxde"]
        with self.assertRaisesRegex(dependencies.DependencyError, "omitted required imports.*QtQuick.Controls.Gxde"):
            self.inventory()

    def test_legacy_gxdekit_is_not_an_accepted_embedded_module(self):
        self.entries.append({"name": "GxdeKit", "type": "module"})
        with self.assertRaisesRegex(dependencies.DependencyError, "Unresolved required/unknown.*GxdeKit"):
            self.inventory()

    def test_missing_shapes_cannot_produce_a_seemingly_complete_depends(self):
        self.entries = [entry for entry in self.entries if entry["name"] != "QtQuick.Shapes"]
        with self.assertRaisesRegex(dependencies.DependencyError, "omitted required imports.*QtQuick.Shapes"):
            self.inventory()

    def test_missing_declared_plugin_is_rejected_even_if_marked_optional(self):
        qmldir = self.imports / "QtQuick/Shapes/qmldir"
        qmldir.write_text("module QtQuick.Shapes\noptional plugin qmlshapesplugin\n", encoding="utf-8")
        self.entries[-1]["plugin"] = "qmlshapesplugin"
        self.entries[-1]["pluginIsOptional"] = True
        with self.assertRaisesRegex(dependencies.DependencyError, "Missing/private QML plugin.*Shapes"):
            self.inventory()

    def test_qml_plugin_alias_is_not_erased_before_ownership_validation(self):
        module = self.imports / "QtQuick/Shapes"
        target = write_elf(module / "libpackaged.so")
        alias = module / "libqmlshapesplugin.so"
        alias.symlink_to(target)
        (module / "qmldir").write_text("module QtQuick.Shapes\nplugin qmlshapesplugin\n", encoding="utf-8")
        self.entries[-1]["plugin"] = "qmlshapesplugin"
        inventory = self.inventory()
        paths = {file for item in inventory["modules"] for file in item["files"]}
        owners = {path: "qt-runtime:amd64" for path in paths | {str(target)} if path != str(alias)}
        packages = dependencies._Packages(ownership_snapshot(owners), "amd64")
        with patch.object(dependencies, "_native_file", side_effect=lambda path: Path(path).resolve(strict=True)):
            with self.assertRaisesRegex(dependencies.DependencyError, "Unowned.*libqmlshapesplugin.so"):
                packages.add(paths)

    def test_prefer_qrc_module_allows_embedded_components_only_with_native_plugin(self):
        module = self.imports / "QtQuick/Controls/Gxde"
        write_elf(module / "libgxde_style_pluginplugin.so")
        (module / "qmldir").write_text(
            "module QtQuick.Controls.Gxde\n"
            "optional plugin gxde_style_pluginplugin\n"
            "prefer :/qt-project.org/imports/QtQuick/Controls/Gxde/\n",
            encoding="utf-8",
        )
        missing_qml = str(module / "GXMainWindow.qml")
        self.entries[0]["plugin"] = "gxde_style_pluginplugin"
        self.entries[0]["components"] = [missing_qml]
        result = self.inventory()
        gxde = next(item for item in result["modules"] if item["name"] == "QtQuick.Controls.Gxde")
        self.assertEqual(gxde["embedded_components"], [missing_qml])
        (module / "qmldir").write_text(
            "module QtQuick.Controls.Gxde\noptional plugin gxde_style_pluginplugin\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(dependencies.DependencyError, "Missing/private QML component"):
            self.inventory()

    def test_malformed_qmldir_is_reported_with_its_source_location(self):
        qmldir = self.imports / "QtQuick/Shapes/qmldir"
        for directive in ("optional", "optional plugin", 'plugin "unterminated'):
            with self.subTest(directive=directive):
                qmldir.write_text(f"module QtQuick.Shapes\n{directive}\n", encoding="utf-8")
                with self.assertRaisesRegex(dependencies.DependencyError, "Malformed qmldir.*Shapes/qmldir:2"):
                    self.inventory()

    def test_unknown_scanner_entry_kind_is_rejected(self):
        self.entries.append({"name": "QtQuick.Unchecked", "type": "unknown"})
        with self.assertRaisesRegex(dependencies.DependencyError, "Unknown, duplicate, or malformed"):
            self.inventory()

    def test_non_json_scanner_output_does_not_produce_dependencies(self):
        with self.assertRaisesRegex(dependencies.DependencyError, "Malformed qmlimportscanner JSON"):
            dependencies._qml_inventory("warning: incomplete scan", self.source, self.imports, {})


if __name__ == "__main__":
    unittest.main()
