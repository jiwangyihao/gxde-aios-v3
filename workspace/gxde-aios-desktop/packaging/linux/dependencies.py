#!/usr/bin/env python3
"""Derive native Debian runtime dependencies without executing the staged ELF."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import struct
import subprocess

from portal_media import BACKGROUND_LOCK, MEDIA_PATH, RUNTIME_PACKAGES
import demucs_runtime


QT_MINIMUM = "6.8.2"
MANAGED_HOST_PREFIX = "usr/libexec/gxde-aios/host/"
COMPUTER_USE_PACKAGE = "gxde-computer-use"
COMPUTER_USE_MINIMUM = "1.1.0"
_EMBEDDED = frozenset({"Gxde.Native", "Gxde.Desktop"})
_STYLE_IMPORTS = frozenset({
    "QtQuick.Controls.Gxde", "QtQuick.Controls.Basic", "QtQuick.Controls.impl", "QtQuick.Shapes",
})
# Debian versions in the fixed upstream sources; not a claim of repository availability.
GXTK7_REQUIREMENTS = {
    "qml6-module-qtquick-controls-gxde": ("gxtk7", "0.1.4-4"),
    "libgxde-bernese-qt6-0": ("gxde-bernese", "1.0.3-gxde6"),
}
_PACKAGE = r"[a-z0-9][a-z0-9+.-]+"
_VERSION = r"[0-9][A-Za-z0-9.+:~\-]*"
_ATOM = re.compile(
    rf"({_PACKAGE})(?::([a-z0-9][a-z0-9-]*))?"
    rf"(?:\s*\((<<|<=|=|>=|>>)\s*({_VERSION})\))?"
)
_MODULE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")


class DependencyError(RuntimeError):
    """The native dependency evidence is missing, incompatible, or ambiguous."""


def inspect_elf(path: Path) -> dict:
    """Read an ELF header only; return its Debian architecture and ELF identity."""
    path = Path(path)
    with path.open("rb") as stream:
        header = stream.read(64)
    if len(header) < 16 or header[:4] != b"\x7fELF":
        raise DependencyError(f"Not an ELF file: {path}")
    elf_class, encoding, ident_version = header[4:7]
    if elf_class not in (1, 2) or encoding not in (1, 2) or ident_version != 1:
        raise DependencyError(f"Invalid ELF class, encoding, or version: {path}")
    size = 52 if elf_class == 1 else 64
    if len(header) < size:
        raise DependencyError(f"Truncated ELF header: {path}")
    order = "<" if encoding == 1 else ">"
    kind, machine, version = struct.unpack_from(order + "HHI", header, 16)
    flags, header_size = struct.unpack_from(order + "IH", header, 36 if elf_class == 1 else 48)
    if version != 1 or header_size != size or kind not in (1, 2, 3, 4):
        raise DependencyError(f"Malformed ELF header: {path}")
    machines = {
        (3, 1, 1): ("i386", "EM_386"),
        (62, 2, 1): ("amd64", "EM_X86_64"),
        (183, 2, 1): ("arm64", "EM_AARCH64"),
        (20, 1, 2): ("powerpc", "EM_PPC"),
        (21, 2, 1): ("ppc64el", "EM_PPC64"),
        (21, 2, 2): ("ppc64", "EM_PPC64"),
        (22, 2, 2): ("s390x", "EM_S390"),
    }
    identity = machines.get((machine, elf_class, encoding))
    if (machine, elf_class, encoding) == (40, 1, 1):
        float_abi = flags & 0x600
        if flags >> 24 == 5 and float_abi in (0x200, 0x400):
            identity = ("armhf" if float_abi == 0x400 else "armel", "EM_ARM")
    if (machine, elf_class, encoding) == (243, 2, 1) and flags & 0x6 == 0x4:
        identity = ("riscv64", "EM_RISCV")
    if identity is None:
        raise DependencyError(
            f"Unsupported or ambiguous Debian ELF architecture: machine={machine}, "
            f"class={elf_class * 32}, encoding={encoding}, flags={flags:#x}: {path}"
        )
    return {
        "architecture": identity[0], "machine": identity[1], "machine_id": machine,
        "elf_class": elf_class * 32, "byte_order": "little" if encoding == 1 else "big",
        "type": {1: "REL", 2: "EXEC", 3: "DYN", 4: "CORE"}[kind], "flags": flags,
    }


class _Commands:
    def __init__(self):
        self.records = []
        self.env = os.environ.copy()
        self.env.update(LC_ALL="C.UTF-8", LANG="C.UTF-8")
        for key in (
            "LD_LIBRARY_PATH", "LD_PRELOAD", "QML_IMPORT_PATH", "QML2_IMPORT_PATH",
            "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH", "DPKG_ADMINDIR", "DPKG_ROOT",
        ):
            if self.env.get(key):
                raise DependencyError(f"Unset {key}: dependency analysis requires native system metadata")
        for key in list(self.env):
            if key.startswith(("DEB_HOST_", "DEB_BUILD_", "DEB_TARGET_")):
                del self.env[key]

    def run(self, argv, *, cwd=None, check=True):
        argv = [str(arg) for arg in argv]
        try:
            result = subprocess.run(
                argv, cwd=cwd, env=self.env, text=True, encoding="utf-8",
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise DependencyError(f"Cannot inspect dependencies using {shlex.join(argv)}: {error}") from error
        self.records.append({
            "argv": argv, "cwd": str(cwd) if cwd is not None else None,
            "returncode": result.returncode, "stdout": result.stdout, "stderr": result.stderr,
        })
        if check and result.returncode:
            raise DependencyError(
                f"Dependency command failed ({result.returncode}): {shlex.join(argv)}\n"
                f"{result.stderr.strip() or result.stdout.strip()}"
            )
        return result


def _require_qt_version(version: str, context: str = "native Qt") -> None:
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise DependencyError(f"Malformed {context} version: {version!r}")
    numbers = tuple(map(int, version.split(".")))
    if numbers[0] != 6 or numbers < (6, 8, 2):
        raise DependencyError(f"Qt >= {QT_MINIMUM} (Qt 6) is required; {context} is {version}")


def _qt_release(version: str) -> str:
    match = re.match(r"(?:[0-9]+:)?([0-9]+\.[0-9]+\.[0-9]+)(?=[+~\-]|$)", version)
    if not match:
        raise DependencyError(f"Malformed Qt Debian source version: {version!r}")
    return match[1]


def _native_file(path: Path) -> Path:
    path = Path(path)
    if not path.is_absolute():
        raise DependencyError(f"Dependency path is not absolute: {path}")
    try:
        resolved = path.resolve(strict=True)
    except OSError as error:
        raise DependencyError(f"Missing dependency file: {path}: {error}") from error
    if not resolved.is_file() or not any(
        resolved.is_relative_to(root) for root in (Path("/usr/lib"), Path("/usr/lib64"), Path("/usr/bin"))
    ):
        raise DependencyError(f"Private/non-system dependency is not packageable: {path} -> {resolved}")
    return resolved


def _lookup_chain(path: Path) -> list[str]:
    """Keep every symlink needed to reach the packaged file, including directories."""
    resolved = _native_file(path)
    remaining = list(reversed(path.parts[1:]))
    current = Path("/")
    links = []
    while remaining:
        part = remaining.pop()
        if part == "..":
            current = current.parent
            continue
        candidate = current / part
        if candidate.is_symlink():
            links.append(str(candidate))
            if len(links) > 40:
                raise DependencyError(f"Too many dependency lookup symlinks: {path}")
            target = candidate.readlink()
            if target.is_absolute():
                current = Path("/")
                remaining.extend(reversed(target.parts[1:]))
            else:
                remaining.extend(reversed(target.parts))
        else:
            current = candidate
    if current != resolved:
        raise DependencyError(f"Dependency lookup changed during inspection: {path}")
    return list(dict.fromkeys([*links, str(resolved)]))


def _parse_owners(output: str, expected: set[str], shared_directories=frozenset()) -> dict[str, tuple[str, ...]]:
    owners = {}
    for line in output.splitlines():
        owner, separator, path = line.partition(": ")
        candidates = tuple(owner.split(", "))
        if (
            not separator or path not in expected
            or not all(re.fullmatch(rf"{_PACKAGE}(?::[a-z0-9-]+)?", item) for item in candidates)
            or (len(candidates) != 1 and path not in shared_directories)
        ):
            raise DependencyError(f"Malformed or ambiguous dpkg file ownership evidence: {line!r}")
        if path in owners and owners[path] != candidates:
            raise DependencyError(f"Multiple package owners for {path}")
        owners[path] = candidates
    missing = expected - owners.keys()
    if missing:
        raise DependencyError(f"Unowned dependency files: {', '.join(sorted(missing))}")
    return owners


def _parse_packages(output: str, architecture: str) -> dict[str, dict]:
    packages = {}
    for line in output.splitlines():
        fields = line.split("\t")
        if len(fields) != 10:
            raise DependencyError(f"Malformed dpkg package metadata: {line!r}")
        name, binary, version, arch, status, source, source_version, provides, essential, depends = fields
        if (
            not re.fullmatch(_PACKAGE, name)
            or binary not in (name, f"{name}:{arch}")
            or not re.fullmatch(_VERSION, version)
            or not re.fullmatch(_PACKAGE, source)
            or not re.fullmatch(_VERSION, source_version)
            or essential not in ("", "yes", "no")
            or binary in packages
        ):
            raise DependencyError(f"Malformed dpkg package identity/version: {line!r}")
        if status not in ("install ok installed", "hold ok installed"):
            raise DependencyError(f"Dependency package is not fully installed: {binary}: {status}")
        if arch not in (architecture, "all"):
            raise DependencyError(f"Foreign dependency package {binary}: {arch}; native architecture is {architecture}")
        provided = _parse_depends(provides) if provides else []
        if any(len(group) != 1 or group[0][2] not in (None, "=") for group in provided):
            raise DependencyError(f"Malformed Provides metadata for {binary}: {provides!r}")
        packages[binary] = {
            "package": name, "binary_package": binary, "version": version,
            "architecture": arch, "status": status, "source": source,
            "source_version": source_version, "provides": provides,
            "essential": essential == "yes", "depends": depends,
        }
    return packages


class _Packages:
    def __init__(self, commands: _Commands, architecture: str):
        self.commands = commands
        self.architecture = architecture
        self.records = {}
        self.files = {}
        self.lookups = {}
        self._qt_checked = set()

    @staticmethod
    def _matches(selector: str, record: dict) -> bool:
        name, separator, architecture = selector.partition(":")
        return record["package"] == name and (not separator or record["architecture"] == architecture)

    def load(self, names) -> None:
        missing = sorted(name for name in set(names) if name not in self.records
                         and not any(self._matches(name, record) for record in self.records.values()))
        if not missing:
            return
        result = self.commands.run([
            "dpkg-query", "--show",
            "--showformat=${Package}\t${binary:Package}\t${Version}\t${Architecture}\t"
            "${Status}\t${source:Package}\t${source:Version}\t${Provides}\t${Essential}\t${Depends}\n", *missing,
        ])
        records = _parse_packages(result.stdout, self.architecture)
        if (any(sum(self._matches(name, record) for record in records.values()) != 1 for name in missing)
            or any(not any(self._matches(name, record) for name in missing) for record in records.values())):
            raise DependencyError(f"Missing or unexpected dpkg package records: {missing!r}")
        for record in records.values():
            identity = (record["source"], record["source_version"])
            if record["source"].startswith("qt6-") and identity not in self._qt_checked:
                _require_qt_version(_qt_release(record["source_version"]), record["binary_package"])
                minimum = _version_floor(record["source_version"], QT_MINIMUM)
                if not _version_at_least(self.commands, record["source_version"], minimum):
                    raise DependencyError(f"Qt >= {QT_MINIMUM} is required; {identity!r} is too old")
                self._qt_checked.add(identity)
        self.records.update(records)

    def named(self, name: str) -> dict:
        selector = f"{name}:{self.architecture}"
        self.load([selector])
        return next(record for record in self.records.values() if self._matches(selector, record))

    def add(self, paths) -> None:
        requested = set()
        for path in paths:
            path = Path(path)
            lookup = str(path)
            if lookup not in self.lookups:
                self.lookups[lookup] = _lookup_chain(path)
            requested.update(self.lookups[lookup])
        paths = sorted(requested - self.files.keys())
        for start in range(0, len(paths), 100):
            batch = paths[start:start + 100]
            result = self.commands.run(["dpkg-query", "--search", *batch], check=False)
            if result.returncode:
                raise DependencyError(f"Unowned dependency files (dpkg-query): {result.stderr.strip()}")
            candidates = _parse_owners(result.stdout, set(batch), {path for path in batch if Path(path).is_dir()})
            shared = {owner for choices in candidates.values() if len(choices) > 1 for owner in choices}
            essential = {owner for owner in shared & self.records.keys() if self.records[owner]["essential"]}
            unknown = sorted(shared - self.records.keys())
            if unknown:
                # Directory claims can survive removal of unrelated packages. Only
                # the selected filesystem owner must pass installed/native checks.
                result = self.commands.run([
                    "dpkg-query", "--show", "--showformat=${binary:Package}\t${Essential}\n", *unknown,
                ])
                flags = {}
                for line in result.stdout.splitlines():
                    fields = line.split("\t")
                    if len(fields) != 2 or fields[0] not in unknown or fields[0] in flags or fields[1] not in ("", "yes", "no"):
                        raise DependencyError(f"Malformed Essential ownership metadata: {line!r}")
                    flags[fields[0]] = fields[1]
                if flags.keys() != set(unknown):
                    raise DependencyError("Missing Essential ownership metadata for shared directory aliases")
                essential.update(owner for owner, flag in flags.items() if flag == "yes")
            owners = {}
            for path, choices in candidates.items():
                if len(choices) == 1:
                    owners[path] = choices[0]
                else:
                    # On merged-/usr systems other packages still list /lib as a
                    # directory. Its Essential filesystem owner supplies the alias.
                    selected = essential.intersection(choices)
                    if len(selected) != 1:
                        raise DependencyError(f"Ambiguous runtime directory alias ownership: {path}: {choices!r}")
                    owners[path] = selected.pop()
            self.load(owners.values())
            self.files.update(owners)

    def evidence(self, path: Path) -> dict:
        chain = self.lookups[str(path)]
        resolved = chain[-1]
        owner = self.files[resolved]
        return {
            "path": str(path), "resolved_path": resolved, "owner": owner,
            "version": self.records[owner]["version"],
            "lookup_chain": [
                {"path": item, "owner": self.files[item], "version": self.records[self.files[item]]["version"]}
                for item in chain
            ],
        }

    def alias_dependencies(self) -> list[tuple[str, dict]]:
        contributions = []
        for lookup, chain in sorted(self.lookups.items()):
            target_owner = self.files[chain[-1]]
            for alias in chain[:-1]:
                owner = self.files[alias]
                if owner == target_owner:
                    continue
                record = self.records[owner]
                spec = record['package'] if record['essential'] else f"{record['package']} (>= {record['version']})"
                contributions.append((spec, {
                    "kind": "runtime-lookup-alias", "lookup": lookup, "path": alias,
                    "owner": owner, "resolved_path": chain[-1], "target_owner": target_owner,
                }))
        return contributions


def _version_floor(version: str, minimum: str) -> str:
    return version.split(":", 1)[0] + ":" + minimum if ":" in version else minimum


def _version_at_least(commands: _Commands, version: str, minimum: str) -> bool:
    result = commands.run(["dpkg", "--compare-versions", version, "ge", minimum], check=False)
    if result.returncode not in (0, 1):
        raise DependencyError(f"Invalid Debian version comparison: {version!r}, {minimum!r}: {result.stderr}")
    return result.returncode == 0


def _require_gxtk7_record(packages: _Packages, record: dict, name: str) -> dict:
    source, minimum = GXTK7_REQUIREMENTS[name]
    if record["package"] != name or record["source"] != source:
        raise DependencyError(f"Genuine GXTK7 dependency must be owned by {name} from {source}: {record!r}")
    if not _version_at_least(packages.commands, record["version"], minimum):
        raise DependencyError(f"Genuine GXTK7 requires {name} >= {minimum}; found {record['version']}")
    return record


def _package_member(packages: _Packages, record: dict, suffix: str) -> Path:
    result = packages.commands.run(["dpkg-query", "--listfiles", record["binary_package"]])
    paths = [Path(line) for line in result.stdout.splitlines() if line.endswith(suffix)]
    if len(paths) != 1:
        raise DependencyError(f"Expected one {suffix} from {record['binary_package']}; found {paths!r}")
    packages.add(paths)
    evidence = packages.evidence(paths[0])
    if evidence["owner"] != record["binary_package"]:
        raise DependencyError(f"Package member resolves to another owner: {paths[0]}: {evidence['owner']}")
    return paths[0]


def _file_evidence(packages: _Packages, path: Path) -> dict:
    value = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(65536), b""):
            value.update(block)
            size += len(block)
    return {**packages.evidence(path), "bytes": size, "sha256": value.hexdigest()}


def preflight_gxtk7() -> dict:
    """Require actual native distro packages before spending time on a Desktop build."""
    commands = _Commands()
    native = commands.run(["dpkg", "--print-architecture"]).stdout.strip()
    packages = _Packages(commands, native)
    names = [f"{name}:{native}" for name in GXTK7_REQUIREMENTS]
    development = f"libgxde-bernese-qt6-dev:{native}"
    packages.load([*names, development])
    records = [_require_gxtk7_record(packages, packages.named(name), name) for name in GXTK7_REQUIREMENTS]
    dev = packages.named("libgxde-bernese-qt6-dev")
    if dev["source"] != "gxde-bernese" or dev["version"] != records[1]["version"]:
        raise DependencyError("Bernese development package must match its native runtime package version")
    qmldir = _package_member(packages, records[0], "/QtQuick/Controls/Gxde/qmldir")
    if not re.search(r"^module\s+QtQuick\.Controls\.Gxde\s*$", qmldir.read_text(encoding="utf-8"), re.MULTILINE):
        raise DependencyError(f"Native GXTK7 qmldir has the wrong module identity: {qmldir}")
    config = _package_member(packages, dev, "/cmake/GxdeBerneseQt6/GxdeBerneseQt6Config.cmake")
    return {"module": "QtQuick.Controls.Gxde", "qml_root": str(qmldir.parents[3]),
            "bernese_prefix": "/usr", "qmldir": packages.evidence(qmldir),
            "bernese_config": packages.evidence(config), "runtime_packages": records,
            "development_package": dev, "commands": commands.records}


def require_gxtk7_depends(expression: str) -> None:
    commands = _Commands()
    groups = _parse_depends(expression)
    for name, (_source, minimum) in GXTK7_REQUIREMENTS.items():
        matches = [group[0] for group in groups if len(group) == 1 and group[0][0] == name
                   and group[0][1] in (None, "native") and group[0][2] in ("=", ">=")]
        if len(matches) != 1 or not _version_at_least(commands, matches[0][3], minimum):
            raise DependencyError(f"Depends must require {name} >= {minimum}, without an alternative substitute")


def external_computer_use(expression: str, *, bound_version: str | None = None) -> bool:
    groups = [group for group in _parse_depends(expression)
              if any(atom[0] == COMPUTER_USE_PACKAGE for atom in group)]
    if not groups:
        if bound_version is not None:
            raise DependencyError('Missing independent gxde-computer-use dependency')
        return False
    _, arch, operator, version = groups[0][0]
    if (len(groups) != 1 or len(groups[0]) != 1 or arch not in (None, "native")
            or operator not in ("=", ">=") or not _version_at_least(_Commands(), version, COMPUTER_USE_MINIMUM)):
        raise DependencyError(f"Depends must require {COMPUTER_USE_PACKAGE} >= {COMPUTER_USE_MINIMUM} without alternatives")
    if bound_version is not None and (operator != '=' or version != bound_version):
        raise DependencyError(f'Depends must pin {COMPUTER_USE_PACKAGE} (= {bound_version}) to the Host binding')
    return True


def require_managed_relations(control: dict) -> None:
    """The only optional backend supplied by APT is the helper, via Depends."""
    for field in ('Depends', 'Pre-Depends', 'Recommends', 'Suggests', 'Conflicts', 'Breaks', 'Provides', 'Replaces'):
        if field not in control:
            continue
        for group in _parse_depends(control[field]):
            for name, *_ in group:
                if name == COMPUTER_USE_PACKAGE and field != 'Depends':
                    raise DependencyError(f'Unexpected {COMPUTER_USE_PACKAGE} in {field}')
                if name in ('chromium', 'chromium-browser', 'chromium-headless-shell', 'google-chrome-stable'):
                    raise DependencyError(f'Managed Host must not depend on a system browser: {name}')


def _helper_dependency(packages: _Packages, binding: dict) -> tuple[str, dict]:
    record = packages.named(COMPUTER_USE_PACKAGE)
    version = record['version']
    expression = f'{COMPUTER_USE_PACKAGE} (= {version})'
    external_computer_use(expression, bound_version=binding['helperVersion'])
    path = _package_member(packages, record, '/usr/bin/' + COMPUTER_USE_PACKAGE)
    if (str(path) != binding['helper'] or path.resolve() != path or not path.stat().st_mode & 0o001
            or inspect_elf(path)['architecture'] != packages.architecture):
        raise DependencyError('Invalid installed native gxde-computer-use executable')
    evidence = _file_evidence(packages, path)
    if evidence['sha256'] != binding['helperSha256']:
        raise DependencyError('Installed gxde-computer-use SHA256 differs from the Host binding')
    return expression, {'kind': 'external-computer-use', **evidence}


def require_portal_media_depends(expression: str) -> None:
    groups = _parse_depends(expression)
    for name in RUNTIME_PACKAGES:
        if not any(len(group) == 1 and group[0][0] == name and group[0][1] is None
                   and group[0][2] in (None, '>=', '=') for group in groups):
            raise DependencyError('PortalMedia Depends must require ' + name + ' without alternatives')
    runtime = [group for group in groups if any(atom[0] == 'python3-onnxruntime' for atom in group)]
    if (len(runtime) != 1 or len(runtime[0]) != 1 or runtime[0][0][2] != '='
            or not _version_at_least(_Commands(), runtime[0][0][3], BACKGROUND_LOCK['runtime']['upstreamVersion'])):
        raise DependencyError('PortalMedia must pin the exact tested python3-onnxruntime package version')


def portal_media_dependencies(stage: Path, packages, commands) -> list[tuple[str, dict]]:
    if not (stage / MEDIA_PATH).is_dir():
        return []
    # Only the system interpreter is run; staged scripts and binaries are never executed.
    query = commands.run(['/usr/bin/python3', '-I', '-B', '-c',
        'import json,sys,PIL.Image,numpy,onnxruntime; '
        f'assert onnxruntime.__version__ in {tuple(BACKGROUND_LOCK["runtime"]["versions"])!r}; '
        'print(json.dumps({"paths": {"python3-pil": PIL.Image.__file__, "python3-numpy": numpy.__file__, '
        '"python3-onnxruntime": onnxruntime.__file__}, "abi": sys.implementation.cache_tag, '
        '"version": list(sys.version_info[:2])}))'])
    runtime = json.loads(query.stdout)
    demucs = json.loads((stage / MEDIA_PATH / 'demucs/runtime.json').read_text(encoding='utf-8'))
    if demucs['python'] != runtime['abi']:
        raise DependencyError('Demucs wheel ABI differs from the packaged system Python')
    paths = {name: Path(path) for name, path in runtime['paths'].items()}
    paths.update({'python3': Path('/usr/bin/python3'), 'ffmpeg': Path('/usr/bin/ffmpeg')})
    packages.load(RUNTIME_PACKAGES)
    packages.add(paths.values())
    contributions = []
    for name in RUNTIME_PACKAGES:
        record = next(record for record in packages.records.values() if record['package'] == name)
        evidence = packages.evidence(paths[name])
        if name != 'python3' and packages.records[evidence['owner']]['package'] != name:
            raise DependencyError('PortalMedia imported dependency is not owned by ' + name)
        relation = '=' if name == 'python3-onnxruntime' else '>='
        contributions.append((f"{name} ({relation} {record['version']})", {'kind': 'portal-media-runtime', **evidence}))
    major, minor = runtime['version']
    contributions.append((f"python3 (<< {major}.{minor + 1})",
                          {'kind': 'portal-media-python-abi', 'python': runtime['abi']}))
    return contributions


def _gxtk7_runtime(packages: _Packages, qml: dict, images: dict) -> dict:
    module = next((item for item in qml["modules"] if item["name"] == "QtQuick.Controls.Gxde"), None)
    if module is None or len(module["plugins"]) != 1:
        raise DependencyError("Genuine QtQuick.Controls.Gxde requires its native QML plugin")
    plugin = Path(module["plugins"][0])
    if "libgxde_style_plugin.so" not in images[str(plugin)]["needed"]:
        raise DependencyError(f"Gxde QML plugin has no upstream backing-library dependency: {plugin}")
    directory = Path(module["path"])
    qmldir = directory / "qmldir"
    declarations = qmldir.read_text(encoding="utf-8")
    typeinfos = re.findall(r"^typeinfo\s+([^\s]+)\s*$", declarations, re.MULTILINE)
    if len(typeinfos) != 1 or not re.fullmatch(r"[A-Za-z0-9_.-]+\.qmltypes", typeinfos[0]):
        raise DependencyError(f"Missing or invalid genuine GXTK7 type information: {qmldir}")
    if "prefer :/qt-project.org/imports/QtQuick/Controls/Gxde/" not in declarations.splitlines():
        raise DependencyError(f"GXTK7 module does not declare its upstream embedded resource root: {qmldir}")
    for name in ("GXMainWindow", "GXSettingsDialog", "GXAbstractDialog"):
        if not re.search(r"^" + name + r"\s+1\.0\s+" + name + r"\.qml\s*$", declarations, re.MULTILINE):
            raise DependencyError(f"Genuine GXTK7 module is missing {name}: {qmldir}")
    backing = directory / "libgxde_style_plugin.so"
    typeinfo = directory / typeinfos[0]
    members = [qmldir, typeinfo, plugin, backing]
    packages.add(members)
    for path in members:
        _require_gxtk7_record(packages, packages.records[packages.evidence(path)["owner"]],
                             "qml6-module-qtquick-controls-gxde")
    backing_elf = inspect_elf(backing)
    if backing_elf["architecture"] != packages.architecture or backing_elf["type"] != "DYN":
        raise DependencyError(f"GXTK7 backing library is not a native shared ELF: {backing}")
    backing_elf.update(_dynamic(backing, packages.commands))
    if "libgxde-bernese-qt6.so.0" not in backing_elf["needed"]:
        raise DependencyError(f"GXTK7 backing library has no native Bernese dependency: {backing}")
    bernese_record = _require_gxtk7_record(packages, packages.named("libgxde-bernese-qt6-0"), "libgxde-bernese-qt6-0")
    bernese = _package_member(packages, bernese_record, "/libgxde-bernese-qt6.so.0")
    bernese_elf = inspect_elf(bernese)
    if bernese_elf["architecture"] != packages.architecture or bernese_elf["type"] != "DYN":
        raise DependencyError(f"Bernese runtime is not a native shared ELF: {bernese}")
    for path in (str(typeinfo), str(backing)):
        if path not in module["files"]:
            module["files"].append(path)
    evidence = {path: _file_evidence(packages, path) for path in [*members, bernese]}
    return {"module": module["name"], "resource_prefix": ":/qt-project.org/imports/QtQuick/Controls/Gxde/",
            "files": [evidence[path] for path in members],
            "backing": {**evidence[backing], "elf": backing_elf},
            "bernese": {**evidence[bernese], "elf": bernese_elf},
            "bernese_package": bernese_record}


def _parse_depends(expression: str) -> list[list[tuple]]:
    if not isinstance(expression, str) or not expression.strip() or "\n" in expression or "\r" in expression:
        raise DependencyError(f"Malformed Debian dependency expression: {expression!r}")
    groups = []
    for group in expression.split(","):
        atoms = []
        for atom in group.split("|"):
            match = _ATOM.fullmatch(atom.strip())
            if not match:
                raise DependencyError(f"Malformed Debian dependency atom: {atom!r}")
            atoms.append(match.groups())
        groups.append(atoms)
    return groups


def _format_atom(atom: tuple) -> str:
    name, arch, operator, version = atom
    return name + (f":{arch}" if arch else "") + (f" ({operator} {version})" if operator else "")


def _dependency_reason(group: list[tuple], packages: _Packages) -> dict:
    owners = set()
    providers = []
    for name, arch, _, _ in group:
        if arch not in (None, "any", packages.architecture):
            raise DependencyError(f"Foreign architecture in derived Depends: {name}:{arch}")
        for owner, record in packages.records.items():
            if record["package"] == name:
                owners.add(owner)
            for provided in _parse_depends(record["provides"]) if record["provides"] else []:
                if provided[0][0] == name:
                    owners.add(owner)
                    providers.append({"dependency": name, "provider": owner, "provides": _format_atom(provided[0])})
    files = sorted(path for path, owner in packages.files.items() if owner in owners)
    if not files:
        raise DependencyError(
            "Dependency has no resolved file/package evidence: " + " | ".join(map(_format_atom, group))
        )
    return {"kind": "dpkg-shlibdeps", "owners": sorted(owners), "files": files, "virtual_providers": providers}


def _merge_depends(contributions: list[tuple[str, dict]], commands: _Commands) -> tuple[str, list[dict]]:
    bounds = {}
    other = {}
    for expression, reason in contributions:
        for group in _parse_depends(expression):
            if len(group) == 1 and group[0][2] in (None, ">="):
                name, arch, _, version = group[0]
                key = (name, arch)
                current, reasons = bounds.setdefault(key, (None, []))
                if version and (not current or _version_at_least(commands, version, current)):
                    current = version
                if reason not in reasons:
                    reasons.append(reason)
                bounds[key] = current, reasons
            else:
                text = " | ".join(map(_format_atom, group))
                reasons = other.setdefault(text, [])
                if reason not in reasons:
                    reasons.append(reason)
    for (name, arch), (version, reasons) in bounds.items():
        text = _format_atom((name, arch, ">=" if version else None, version))
        other.setdefault(text, []).extend(reasons)
    evidence = [{"dependency": text, "reasons": other[text]} for text in sorted(other)]
    if not evidence:
        raise DependencyError("No runtime dependencies were derived")
    return ", ".join(item["dependency"] for item in evidence), evidence


def _source_imports(source: Path) -> dict[str, list[dict]]:
    imports = {}
    for path in sorted(source.rglob("*")):
        if not path.is_file() or path.suffix not in (".qml", ".js"):
            continue
        text = path.read_text(encoding="utf-8")
        # The native scanner remains authoritative. These declarations attach source
        # locations and distinguish direct requirements from optional qmldir imports.
        text = re.sub(r"/\*.*?\*/", lambda match: "\n" * match[0].count("\n"), text, flags=re.S)
        for number, line in enumerate(text.splitlines(), 1):
            match = re.match(r"\s*\.?import\s+([A-Za-z_][A-Za-z0-9_.]*)\b", line)
            if match:
                imports.setdefault(match[1], []).append({"file": str(path), "line": number, "declaration": line.strip()})
    return imports


def _qml_inventory(output: str, source: Path, import_root: Path, direct: dict) -> dict:
    import_root_resolved = import_root.resolve()
    try:
        entries = json.loads(output)
    except json.JSONDecodeError as error:
        raise DependencyError(f"Malformed qmlimportscanner JSON: {error}") from error
    if not isinstance(entries, list) or not entries:
        raise DependencyError("qmlimportscanner did not return a nonempty import array")
    modules = {}
    local = []
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            raise DependencyError(f"Malformed QML import evidence: {entry!r}")
        name, kind = entry["name"], entry.get("type")
        if kind in ("javascript", "directory"):
            value = entry.get("path")
            if not isinstance(value, str) or not Path(value).is_absolute():
                raise DependencyError(f"Unresolved local QML import: {entry!r}")
            path = Path(value).resolve()
            if not path.exists() or not path.is_relative_to(source):
                raise DependencyError(f"Local QML import escapes the embedded source: {entry!r}")
            local.append(entry)
        elif kind == "module" and _MODULE.fullmatch(name) and name not in modules:
            modules[name] = entry
        else:
            raise DependencyError(f"Unknown, duplicate, or malformed QML import evidence: {entry!r}")
    required = set(direct) | set(_STYLE_IMPORTS)
    optional = {}
    resolved = []
    embedded = []
    for name, entry in sorted(modules.items()):
        if name in _EMBEDDED:
            if entry.get("path"):
                raise DependencyError(f"Embedded QML module unexpectedly resolves outside its static resource: {entry!r}")
            embedded.append({"name": name, "reason": "statically linked application QML module", "imports": direct.get(name, [])})
            continue
        value = entry.get("path")
        if not value:
            continue
        if not isinstance(value, str) or not Path(value).is_absolute():
            raise DependencyError(f"Malformed QML module path: {entry!r}")
        path = Path(value)
        if not path.resolve().is_relative_to(import_root_resolved) or not path.is_dir():
            raise DependencyError(f"Private/non-native QML module: {name}: {path}")
        qmldir = path / "qmldir"
        if not qmldir.is_file():
            raise DependencyError(f"QML module {name} has no qmldir: {qmldir}")
        declarations = []
        plugins = []
        module_names = []
        prefers = []
        for number, line in enumerate(qmldir.read_text(encoding="utf-8").splitlines(), 1):
            try:
                tokens = shlex.split(line, comments=True)
            except ValueError as error:
                raise DependencyError(f"Malformed qmldir directive at {qmldir}:{number}: {error}") from error
            if not tokens:
                continue
            if tokens[0] == "module":
                module_names.append(tokens[1:])
            if tokens[0] == "prefer" and len(tokens) == 2:
                prefers.append(tokens[1])
            is_optional = tokens[:2] == ["optional", "import"]
            if tokens[0] in ("import", "depends") or tokens[:2] in (["optional", "import"], ["default", "import"]):
                offset = 2 if tokens[0] in ("optional", "default") else 1
                if len(tokens) <= offset or not _MODULE.fullmatch(tokens[offset]):
                    raise DependencyError(f"Malformed qmldir import at {qmldir}:{number}")
                dependency = tokens[offset]
                declaration = {"module": dependency, "optional": is_optional, "file": str(qmldir), "line": number}
                declarations.append(declaration)
                if is_optional:
                    optional.setdefault(dependency, []).append(declaration)
                else:
                    required.add(dependency)
            plugin_tokens = tokens[1:] if tokens[0] == "optional" else tokens
            if not plugin_tokens:
                raise DependencyError(f"Malformed qmldir directive at {qmldir}:{number}")
            if plugin_tokens[0] == "plugin":
                if len(plugin_tokens) not in (2, 3) or not re.fullmatch(r"[A-Za-z0-9_]+", plugin_tokens[1]):
                    raise DependencyError(f"Malformed qmldir plugin at {qmldir}:{number}")
                plugin_dir = path / plugin_tokens[2] if len(plugin_tokens) == 3 else path
                plugin = plugin_dir / f"lib{plugin_tokens[1]}.so"
                if not plugin.resolve().is_relative_to(import_root_resolved) or not plugin.is_file():
                    raise DependencyError(f"Missing/private QML plugin for {name}: {plugin}")
                plugins.append((plugin_tokens[1], str(plugin)))
        if module_names != [[name]]:
            raise DependencyError(f"QML module identity disagrees with qmldir: {name}: {qmldir}")
        scanner_plugins = entry.get("plugin", "")
        if not isinstance(scanner_plugins, str) or set(scanner_plugins.split()) != {item[0] for item in plugins}:
            raise DependencyError(f"QML scanner/plugin declarations disagree for {name}")
        components = entry.get("components", [])
        if not isinstance(components, list) or not all(isinstance(item, str) for item in components):
            raise DependencyError(f"Malformed QML component evidence for {name}")
        files = {str(qmldir), *(item[1] for item in plugins)}
        embedded_components = []
        qrc_backed = bool(plugins and prefers and all(item.startswith(":/") for item in prefers))
        module_dir_resolved = path.resolve()
        for component in components:
            file = Path(component)
            resolved_file = file.resolve(strict=False)
            if not file.is_absolute() or not resolved_file.is_relative_to(import_root_resolved):
                raise DependencyError(f"Missing/private QML component for {name}: {component}")
            if file.is_file():
                files.add(str(file))
            elif qrc_backed and resolved_file.is_relative_to(module_dir_resolved):
                embedded_components.append(component)
            else:
                raise DependencyError(f"Missing/private QML component for {name}: {component}")
        resolved.append({
            "name": name, "path": str(path), "imports": direct.get(name, []),
            "qmldir_imports": declarations, "files": sorted(files),
            "embedded_components": sorted(embedded_components),
            "plugins": [item[1] for item in plugins],
            "required_for_gxtk7": name in _STYLE_IMPORTS,
        })
    missing = required - modules.keys() - _EMBEDDED
    if missing:
        raise DependencyError(f"Native QML scan omitted required imports: {', '.join(sorted(missing))}")
    unavailable = []
    for name, entry in sorted(modules.items()):
        if name in _EMBEDDED or entry.get("path"):
            continue
        if name in required or name not in optional:
            raise DependencyError(f"Unresolved required/unknown QML module: {name}")
        unavailable.append({"name": name, "optional_declarations": optional[name]})
    return {"modules": resolved, "embedded": embedded, "local_imports": local, "optional_unavailable": unavailable}


def _dynamic(path: Path, commands: _Commands, installed_path: Path | None = None) -> dict:
    result = commands.run(["readelf", "--dynamic", "--wide", path])
    needed = []
    search = []
    origin = path.parent if installed_path is None else installed_path.parent
    for line in result.stdout.splitlines():
        if "(NEEDED)" in line:
            match = re.search(r"\(NEEDED\)\s+Shared library: \[([^\]]+)\]", line)
            if not match or "/" in match[1] or any(char.isspace() for char in match[1]):
                raise DependencyError(f"Malformed/private ELF dependency in {path}: {line.strip()}")
            needed.append(match[1])
        elif "(RPATH)" in line or "(RUNPATH)" in line:
            match = re.search(r"\((RPATH|RUNPATH)\).*\[([^\]]*)\]", line)
            if not match:
                raise DependencyError(f"Malformed ELF library search path in {path}: {line.strip()}")
            for value in match[2].split(":"):
                expanded = value.replace("${ORIGIN}", str(origin)).replace("$ORIGIN", str(origin))
                directory = Path(expanded)
                if not value or "$" in expanded or not directory.is_absolute() or not any(
                    directory.resolve().is_relative_to(root)
                    for root in (Path("/usr/lib"), Path("/usr/lib64"), Path("/usr/bin"))
                ):
                    raise DependencyError(f"Private ELF {match[1]} in {path}: {value!r}")
                search.append({"tag": match[1], "value": value, "directory": str(directory.resolve())})
    if not needed:
        raise DependencyError(f"ELF has no discoverable dynamic dependencies: {path}")
    return {"needed": sorted(set(needed)), "search_paths": search}


def _shlibdeps_depends(output: str) -> str:
    depends = None
    for line in output.splitlines():
        if line.startswith("shlibs:Depends=") and depends is None:
            depends = line.removeprefix("shlibs:Depends=")
        elif line and not line.startswith("dpkg-shlibdeps: debug:"):
            raise DependencyError(f"Malformed dpkg-shlibdeps output: {line!r}")
    if depends is None:
        raise DependencyError("Missing dpkg-shlibdeps Depends field")
    return depends


def _resolved_libraries(output: str, inputs: dict[str, dict]) -> dict[str, list[dict]]:
    resolved = {path: {} for path in inputs}
    current = None
    seen = set()
    for line in output.splitlines():
        scan = re.search(r">> Scanning (.+) \(for Depends field\)$", line)
        library = re.search(r"\bLibrary (\S+) found in (.+)$", line)
        if scan:
            current = scan[1]
            if current not in inputs or current in seen:
                raise DependencyError(f"Unexpected dpkg-shlibdeps ELF evidence: {line}")
            seen.add(current)
        elif library:
            if current is None or library[1] not in inputs[current]["needed"]:
                raise DependencyError(f"Unexpected dpkg-shlibdeps library evidence: {line}")
            path = str(Path(library[2]))
            canonical = str(_native_file(Path(path)))
            previous = resolved[current].setdefault(library[1], {"resolved_path": canonical, "lookups": set()})
            if previous["resolved_path"] != canonical:
                raise DependencyError(f"Ambiguous system library resolution: {library[1]}: {previous['resolved_path']}, {canonical}")
            previous["lookups"].add(path)
        elif "Skipping shlibs+objdump info for private library" in line:
            raise DependencyError(f"Private library lacks usable dependency metadata: {line}")
    if seen != inputs.keys():
        raise DependencyError("Incomplete dpkg-shlibdeps scan evidence")
    evidence = {}
    for path, libraries in resolved.items():
        missing = set(inputs[path]["needed"]) - libraries.keys()
        if missing:
            raise DependencyError(f"Unresolved ELF dependencies for {path}: {', '.join(sorted(missing))}")
        evidence[path] = []
        for soname in sorted(libraries):
            lookups = sorted(libraries[soname]["lookups"])
            evidence[path].append({"soname": soname, "path": lookups[0], "lookup_paths": lookups})
    return evidence


def _host_elf_needed(path: Path, commands: _Commands, *, bundle_root: Path | None = None) -> list[str]:
    result = commands.run(["readelf", "--dynamic", "--wide", path])
    needed = []
    for line in result.stdout.splitlines():
        if "(NEEDED)" in line:
            match = re.search(r"\(NEEDED\)\s+Shared library: \[([^\]]+)\]", line)
            if not match or "/" in match[1] or any(char.isspace() for char in match[1]):
                raise DependencyError(f"Malformed/private ELF dependency in {path}: {line.strip()}")
            needed.append(match[1])
        elif bundle_root is not None and ("(RPATH)" in line or "(RUNPATH)" in line):
            match = re.search(r"\((RPATH|RUNPATH)\).*\[([^\]]*)\]", line)
            if not match:
                raise DependencyError(f"Malformed Demucs ELF search path: {path}")
            for value in match[2].split(":"):
                expanded = value.replace("${ORIGIN}", str(path.parent)).replace("$ORIGIN", str(path.parent))
                directory = Path(expanded)
                local = (re.fullmatch(r"\$(?:ORIGIN|\{ORIGIN\})(?:/[^$:]*)?", value)
                         and directory.resolve().is_relative_to(bundle_root.resolve()))
                system = ("$" not in expanded and directory.is_absolute()
                          and any(directory.resolve().is_relative_to(root)
                                  for root in (Path("/usr/lib"), Path("/usr/lib64"))))
                if not local and not system:
                    raise DependencyError(f"Demucs ELF search path escapes its locked bundle: {value!r}")
    return sorted(set(needed))


def _resolve_system_sonames(sonames: set[str], architecture: str, commands: _Commands) -> dict[str, Path]:
    if not sonames:
        return {}
    ldconfig = shutil.which("ldconfig") or "/usr/sbin/ldconfig"
    result = commands.run([ldconfig, "-p"])
    candidates: dict[str, list[Path]] = {}
    for line in result.stdout.splitlines():
        match = re.match(r"^\s*(\S+)\s+\([^)]*\)\s+=>\s+(\S+)\s*$", line)
        if not match or match[1] not in sonames:
            continue
        candidates.setdefault(match[1], []).append(Path(match[2]))
    resolved = {}
    for soname in sorted(sonames):
        for candidate in candidates.get(soname, []):
            try:
                actual = _native_file(candidate)
                identity = inspect_elf(actual)
            except DependencyError:
                continue
            if identity["architecture"] == architecture and identity["type"] == "DYN":
                resolved[soname] = candidate
                break
        if soname not in resolved:
            raise DependencyError(f"Unresolved managed-host system library: {soname}")
    return resolved


def analyze(stage: Path, qml_source: Path, work: Path, *, external_helper: bool = False,
            helper_binding: dict | None = None) -> dict:
    """Return native Depends and file-backed evidence for this installed snapshot.

    ``work`` is outside the payload and retains the dpkg inspection control file.
    No package installation, network access, or staged program execution occurs.
    """
    stage, qml_source, work = (Path(path).resolve() for path in (stage, qml_source, work))
    if not stage.is_dir() or not qml_source.is_dir():
        raise DependencyError("Dependency analysis requires existing stage and QML source directories")
    if work.is_relative_to(stage):
        raise DependencyError("Dependency evidence/work directory must be outside the staged payload")
    commands = _Commands()
    native = commands.run(["dpkg", "--print-architecture"]).stdout.strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", native):
        raise DependencyError(f"Malformed native Debian architecture: {native!r}")
    elf = []
    managed_host_elf = []
    demucs_elf = []
    for path in sorted(stage.rglob("*")):
        if not path.is_file():
            continue
        if not path.resolve().is_relative_to(stage):
            raise DependencyError(f"Staged file escapes the payload: {path}")
        if path.is_symlink():
            continue
        with path.open("rb") as stream:
            magic = stream.read(4)
        if magic != b"\x7fELF":
            continue
        identity = inspect_elf(path)
        if identity["architecture"] != native or identity["type"] not in ("EXEC", "DYN"):
            raise DependencyError(f"Staged ELF {path} is {identity['architecture']}/{identity['type']}; native architecture is {native}")
        staged_path = path.relative_to(stage).as_posix()
        entry = {"path": str(path), "staged_path": staged_path, **identity}
        if staged_path.startswith(MANAGED_HOST_PREFIX):
            managed_host_elf.append(entry)
        elif staged_path.startswith(MEDIA_PATH + "/demucs/python/"):
            demucs_elf.append(entry)
        else:
            elf.append(entry)
    executable = stage / "usr/bin/gxde-aios-desktop"
    if str(executable) not in {item["path"] for item in elf}:
        raise DependencyError(f"Missing staged Desktop ELF: {executable}")

    qtpaths = shutil.which("qtpaths6")
    if not qtpaths:
        raise DependencyError("Native Qt qtpaths6 is required for dependency discovery")
    query = commands.run([qtpaths, "--query"])
    properties = {}
    for line in query.stdout.splitlines():
        key, separator, value = line.partition(":")
        if not separator or key in properties:
            raise DependencyError(f"Malformed qtpaths6 metadata: {line!r}")
        properties[key] = value
    version = properties.get("QT_VERSION", "")
    _require_qt_version(version)
    if properties.get("QT_SYSROOT"):
        raise DependencyError("A cross-compiled/sysroot Qt is not a native dependency source")
    roots = {}
    for key in ("QT_INSTALL_QML", "QT_INSTALL_PLUGINS", "QT_INSTALL_LIBEXECS"):
        value = properties.get(key, "")
        if not value or not Path(value).is_absolute():
            raise DependencyError(f"Missing/invalid native Qt path: {key}={value!r}")
        path = Path(value)
        if not path.is_dir() or not path.resolve().is_relative_to(Path("/usr/lib")):
            raise DependencyError(f"Private/non-native Qt installation: {key}={value}")
        roots[key] = path
    scanner = roots["QT_INSTALL_LIBEXECS"] / "qmlimportscanner"
    packages = _Packages(commands, native)
    packages.add([Path(qtpaths), scanner])
    tools = []
    for tool in (Path(qtpaths), scanner):
        identity = inspect_elf(tool)
        evidence = packages.evidence(tool)
        owner = packages.records[evidence["owner"]]
        if identity["architecture"] != native or not owner["source"].startswith("qt6-"):
            raise DependencyError(f"Qt discovery tool is not from native Qt packages: {tool}")
        if _qt_release(owner["source_version"]) != version:
            raise DependencyError(f"Qt tool version disagrees with qtpaths6 {version}: {tool}: {owner['source_version']}")
        tools.append({**evidence, **identity})
    # Runtime lookups have their own ownership scope, even if a tool used the same
    # filesystem alias. Build-time tool packages never become runtime dependencies.
    packages = _Packages(commands, native)

    scan = commands.run([scanner, "-rootPath", qml_source, "-importPath", roots["QT_INSTALL_QML"]])
    qml = _qml_inventory(scan.stdout, qml_source, roots["QT_INSTALL_QML"], _source_imports(qml_source))
    allowed_missing = {path for module in qml["modules"] for path in module.get("embedded_components", [])}
    unexpected_stderr = []
    for line in scan.stderr.splitlines():
        text = line.strip()
        if not text:
            continue
        match = re.fullmatch(r"Cannot open input file (.+):No such file or directory", text)
        if match and match[1] in allowed_missing:
            continue
        unexpected_stderr.append(text)
    if unexpected_stderr:
        raise DependencyError(
            "Native QML scanner reported incomplete/invalid source imports: " + "\n".join(unexpected_stderr)
        )
    qml.update(source=str(qml_source), import_path=str(roots["QT_INSTALL_QML"]), scanner=str(scanner))
    plugins = [
        {"role": "X11 QPA backend", "path": str(roots["QT_INSTALL_PLUGINS"] / "platforms/libqxcb.so")},
        {"role": "SVG image loading", "path": str(roots["QT_INSTALL_PLUGINS"] / "imageformats/libqsvg.so")},
        {"role": "SVG application icons", "path": str(roots["QT_INSTALL_PLUGINS"] / "iconengines/libqsvgicon.so")},
    ]
    dynamic_files = {file for module in qml["modules"] for file in module["files"]}
    dynamic_files.update(plugin["path"] for plugin in plugins)
    packages.add(dynamic_files)
    inputs = {
        item["path"]: _dynamic(Path(item["path"]), commands, Path("/") / item["staged_path"])
        for item in elf
    }
    plugin_paths = {file for module in qml["modules"] for file in module["plugins"]}
    plugin_paths.update(plugin["path"] for plugin in plugins)
    system_plugins = {}
    for path in sorted(plugin_paths):
        identity = inspect_elf(Path(path))
        if identity["architecture"] != native or identity["type"] != "DYN":
            raise DependencyError(f"Qt plugin architecture/type is not native: {path}: {identity}")
        system_plugins[path] = {**_dynamic(Path(path), commands), **identity}
    gxtk7 = _gxtk7_runtime(packages, qml, system_plugins)

    work.mkdir(parents=True, exist_ok=True)
    control_dir = work / "shlibdeps" / "debian"
    control_dir.mkdir(parents=True, exist_ok=False)
    control = control_dir / "control"
    control.write_text(
        "Source: gxde-aios-desktop-local\nSection: x11\nPriority: optional\n"
        "Maintainer: Local Build <local-build@invalid>\n\n"
        "Package: gxde-aios-desktop\nArchitecture: any\n"
        "Description: Local native dependency inspection\n", encoding="utf-8",
    )
    shlibs = commands.run(["dpkg-shlibdeps", "-O", "-v", *(f"-e{path}" for path in sorted(inputs))], cwd=control_dir.parent)
    shlibs_depends = _shlibdeps_depends(shlibs.stdout)
    groups = _parse_depends(shlibs_depends)
    libraries = _resolved_libraries(shlibs.stdout + "\n" + shlibs.stderr, inputs)
    packages.add(path for values in libraries.values() for library in values for path in library["lookup_paths"])
    for consumer, values in libraries.items():
        for library in values:
            identity = inspect_elf(Path(library["path"]))
            if identity["architecture"] != native or identity["type"] != "DYN":
                raise DependencyError(f"Resolved library is not native: {library['path']}: {identity}")
            library["lookups"] = [packages.evidence(Path(path)) for path in library.pop("lookup_paths")]
            library.update(library["lookups"][0], elf=identity)
        inputs[consumer]["libraries"] = values
    for item in elf:
        item.update(inputs[item["path"]])
    contributions = [
        (" | ".join(map(_format_atom, group)), _dependency_reason(group, packages)) for group in groups
    ]
    shlibs_packages = {atom[0] for group in groups for atom in group}
    if managed_host_elf:
        manifest = stage / MANAGED_HOST_PREFIX / "gxde-host-runtime.json"
        if not manifest.is_file():
            raise DependencyError(f"Staged managed host ELFs require {manifest}")
        bundled_libs = {Path(item["staged_path"]).name for item in managed_host_elf if item["type"] == "DYN"}
        host_system_needed = set()
        for item in managed_host_elf:
            needed = _host_elf_needed(Path(item["path"]), commands)
            item["needed"] = needed
            host_system_needed.update(name for name in needed if name not in bundled_libs)
        resolved_host_libs = _resolve_system_sonames(host_system_needed, native, commands)
        packages.add(resolved_host_libs.values())
        for soname, lib_path in sorted(resolved_host_libs.items()):
            evidence = packages.evidence(lib_path)
            record = packages.records[evidence["owner"]]
            if record["package"] not in shlibs_packages:
                contributions.append((f"{record['package']} (>= {record['version']})", {
                    "kind": "managed-host-system-lib", "soname": soname, **evidence,
                }))
    if demucs_elf:
        # This exception is solely the hash-verified library payload, never arbitrary
        # media paths. Keep Desktop/Qt's stricter system-library policy unchanged.
        media_root = stage / MEDIA_PATH
        bundle_root = media_root / "demucs/python"
        expected = demucs_runtime.expected_files(media_root / "demucs")
        bundled = {Path(item["path"]).name for item in demucs_elf if item["type"] == "DYN"}
        system_needed = set()
        for item in demucs_elf:
            path = Path(item["path"])
            if expected.get(path.relative_to(media_root).as_posix()) != demucs_runtime.digest(path):
                raise DependencyError(f"Demucs native library differs from the pinned wheel: {path}")
            needed = _host_elf_needed(path, commands, bundle_root=bundle_root)
            item["needed"] = needed
            # Importing torch preloads its own SONAMEs for torchaudio's extensions.
            item["bundled_needed"] = sorted(set(needed) & bundled)
            system_needed.update(name for name in needed if name not in bundled)
        resolved = _resolve_system_sonames(system_needed, native, commands)
        packages.add(resolved.values())
        for soname, lib_path in sorted(resolved.items()):
            evidence = packages.evidence(lib_path)
            record = packages.records[evidence["owner"]]
            if record["package"] not in shlibs_packages:
                contributions.append((f"{record['package']} (>= {record['version']})", {
                    "kind": "portal-demucs-system-lib", "soname": soname, **evidence,
                }))
    contributions.extend(portal_media_dependencies(stage, packages, commands))
    contributions.extend(packages.alias_dependencies())
    bernese = gxtk7["bernese_package"]
    contributions.append((f"{bernese['package']} (>= {bernese['version']})", {
        "kind": "genuine-bernese-runtime", **gxtk7["bernese"],
    }))
    for module in qml["modules"]:
        module["files"] = [packages.evidence(Path(file)) for file in module["files"]]
        for owner in sorted({file["owner"] for file in module["files"]}):
            record = packages.records[owner]
            contributions.append((f"{record['package']} (>= {record['version']})", {
                "kind": "qml-owner", "module": module["name"], "owner": owner,
                "files": [file["path"] for file in module["files"] if file["owner"] == owner],
                "imports": module["imports"], "required_for_gxtk7": module["required_for_gxtk7"],
            }))
    for plugin in plugins:
        plugin.update(packages.evidence(Path(plugin["path"])))
        plugin["elf"] = system_plugins[plugin["path"]]
        record = packages.records[plugin["owner"]]
        contributions.append((f"{record['package']} (>= {record['version']})", {"kind": "plugin-owner", **plugin}))
    core = [library for item in elf for library in item["libraries"] if library["soname"] == "libQt6Core.so.6"]
    if not core:
        raise DependencyError("Staged Desktop ELF has no system Qt 6 Core dependency")
    core_owner = packages.records[core[0]["owner"]]
    if core_owner["source"] != "qt6-base" or _qt_release(core_owner["source_version"]) != version:
        raise DependencyError(f"Staged Qt Core and native Qt tools do not agree: {core_owner!r}; qtpaths6={version}")
    contributions.append((f"{core_owner['package']} (>= {_version_floor(core_owner['version'], QT_MINIMUM)})", {
        "kind": "desktop-qt-minimum", "minimum": QT_MINIMUM, "file": core[0]["path"], "owner": core[0]["owner"],
    }))
    if helper_binding is not None:
        contributions.append(_helper_dependency(packages, helper_binding))
    elif external_helper:
        contributions.append((f"{COMPUTER_USE_PACKAGE} (>= {COMPUTER_USE_MINIMUM})",
                              {"kind": "external-computer-use", "minimum": COMPUTER_USE_MINIMUM}))
    depends, reasons = _merge_depends(contributions, commands)
    system = platform.freedesktop_os_release()
    if not all(system.get(key) for key in ("ID", "VERSION_ID", "PRETTY_NAME")):
        raise DependencyError("Native os-release does not identify ID, VERSION_ID and PRETTY_NAME")
    target = {"id": system["ID"], "version_id": system["VERSION_ID"], "pretty_name": system["PRETTY_NAME"]}
    check = commands.run(["dpkg-checkbuilddeps", "-I", "-a", native, "-d", depends, "-c", "", control], check=False)
    if check.returncode:
        raise DependencyError(f"Current installed snapshot does not satisfy derived Depends: {check.stderr.strip()}")
    return {
        "architecture": native, "depends": depends, "target": target,
        "helper_binding": helper_binding,
        "qt": {"version": version, "minimum": QT_MINIMUM, "tools": tools, "core": core[0]},
        "elf": elf, "managed_host_elf": managed_host_elf, "portal_demucs_elf": demucs_elf, "qml": qml, "plugins": plugins,
        "gxtk7": gxtk7,
        "system_plugin_elf": system_plugins,
        "packages": [packages.records[key] for key in sorted(packages.records)],
        "dependency_reasons": reasons,
        "shlibdeps": {"depends": shlibs_depends, "control": str(control), "inputs": inputs},
        "dynamic_dependency_version_policy": "QML/plugin owners are bounded to the inspected installed package version; their declared Depends cover system-internal libraries. Only packaged ELF bounds come from dpkg-shlibdeps.",
        "installed_check": {
            "tool": "dpkg-checkbuilddeps", "satisfied": True, "scope": "current-installed-snapshot",
            "target": target, "read_only": True, "native_package_installation": False,
            "clean_distro_availability": "not_checked", "install_transaction": "not_tested",
            "statement": "Only this host's installed package database satisfies Depends; no clean Ubuntu/GXDE/Debian release availability or installation transaction is proven.",
        },
        "commands": commands.records,
    }
