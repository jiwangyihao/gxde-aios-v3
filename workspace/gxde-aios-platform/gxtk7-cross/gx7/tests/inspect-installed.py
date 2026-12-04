#!/usr/bin/env python3
"""Inspect installed artifacts without loading them (including foreign-OS DSOs).

This is deliberately not a runtime test. Pair it with gx7-installed-consumer
on the target OS before making any instantiation, rendering, or native claim.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import sys


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def binary_kind(path):
    with path.open("rb") as stream:
        header = stream.read(64)
        if header[:4] == b"\x7fELF" and len(header) >= 20:
            order = "<" if header[5] == 1 else ">"
            return {"format": "ELF", "bits": {1: 32, 2: 64}.get(header[4]),
                    "machine": struct.unpack(order + "H", header[18:20])[0]}
        if header[:2] == b"MZ" and len(header) == 64:
            stream.seek(struct.unpack("<I", header[60:64])[0])
            signature = stream.read(6)
            if signature[:4] == b"PE\0\0" and len(signature) == 6:
                return {"format": "PE", "machine": struct.unpack("<H", signature[4:])[0]}
        if header[:4] in (b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe",
                          b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe",
                          b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca",
                          b"\xca\xfe\xba\xbf", b"\xbf\xba\xfe\xca"):
            return {"format": "Mach-O", "magic": header[:4].hex()}
    return {"format": "unrecognized"}


def qmldir(text):
    exports = {}
    metadata = {}
    for line in text.splitlines():
        fields = line.split("#", 1)[0].split()
        if not fields:
            continue
        if fields[0] in ("module", "plugin", "typeinfo", "classname", "prefer") and len(fields) >= 2:
            metadata[fields[0]] = fields[1]
        elif fields[:2] == ["optional", "plugin"] and len(fields) >= 3:
            metadata["plugin"] = fields[2]
        if not fields[-1].endswith(".qml"):
            continue
        internal = fields[0] == "internal"
        singleton = fields[0] == "singleton"
        offset = int(internal or singleton)
        if len(fields) < offset + 2:
            raise ValueError("Malformed qmldir declaration: " + line)
        name = fields[offset]
        if name in exports:
            raise ValueError("Duplicate qmldir type: " + name)
        entry = {"file": fields[-1], "internal": internal, "singleton": singleton}
        if not internal:
            if len(fields) != offset + 3:
                raise ValueError("Missing public qmldir version: " + line)
            entry["version"] = fields[offset + 1]
        exports[name] = entry
    return metadata, exports


def component_blocks(text):
    offset = 0
    pattern = re.compile(r"\bComponent\s*\{")
    while True:
        match = pattern.search(text, offset)
        if not match:
            return
        start = index = match.end()
        depth, quoted, escaped = 1, False, False
        while index < len(text) and depth:
            char = text[index]
            if quoted:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    quoted = False
            elif char == '"':
                quoted = True
            elif text[index:index + 2] == "//":
                newline = text.find("\n", index)
                index = len(text) if newline < 0 else newline
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
            index += 1
        if depth:
            raise ValueError("Unbalanced qmltypes Component")
        yield text[start:index - 1]
        offset = index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qml-root", default=os.environ.get("GX7_QML_ROOT"),
                        help="Installed root containing QtQuick/Controls/Gxde")
    parser.add_argument("--evidence", type=Path, help="Optional JSON evidence path; stdout is always JSON")
    parser.add_argument("--qt-version", help="Build-record Qt version (reported, not runtime-observed)")
    arguments = parser.parse_args()
    if not arguments.qml_root:
        parser.error("--qml-root or GX7_QML_ROOT is required")
    fixture_path = Path(__file__).with_name("upstream-inventory.json")
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    directory = Path(arguments.qml_root).resolve() / "QtQuick/Controls/Gxde"
    report = {"schema": 1, "mode": "artifact-inspection", "evidenceLevel": "build-only-dso",
              "moduleDirectory": str(directory), "upstreamCommit": fixture["commit"],
              "fixtureSha256": sha256(fixture_path), "qtBuildVersionReported": arguments.qt_version,
              "qtRuntimeVersion": None, "runtimeInstantiated": False, "visibleControls": False,
              "embeddedResourcesChecked": False, "nativePlatformCertification": "os-unverified",
              "limits": "Metadata/file inspection only. No DSO is loaded, no QML/assets are instantiated, and no native behavior is observed.",
              "checks": []}

    def check(name, condition, detail):
        report["checks"].append({"name": name, "status": "pass" if condition else "fail", "detail": detail})

    try:
        metadata, exports = qmldir((directory / "qmldir").read_text(encoding="utf-8"))
        expected = {}
        for kind in fixture["qmlTypes"]:
            entry = {key: kind[key] for key in ("file", "internal", "singleton")}
            if not kind["internal"]:
                entry["version"] = fixture["version"]
            expected[kind["name"]] = entry
        check("module-uri", metadata.get("module") == fixture["module"], metadata.get("module"))
        check("full-public-internal-metadata", exports == expected, {"expected": expected, "actual": exports})
        check("plugin-only-install", not any(directory.rglob("*.qml")), "Loose source QML must not supply the installed module")
        typeinfo_name = metadata.get("typeinfo", "")
        if not typeinfo_name or Path(typeinfo_name).is_absolute() or ".." in Path(typeinfo_name).parts:
            raise ValueError("Missing or nonlocal installed typeinfo path")
        native = {}
        for block in component_blocks((directory / typeinfo_name).read_text(encoding="utf-8")):
            class_name = re.search(r'(?:^|\n)\s*name:\s*"([^"]+)"', block)
            declarations = re.search(r"\bexports\s*:\s*\[([^\]]*)\]", block)
            if not declarations:
                continue
            for name in re.findall(r'"QtQuick\.Controls\.Gxde/([^"]+)"', declarations[1]):
                if name in native:
                    raise ValueError("Duplicate native export: " + name)
                native[name] = class_name[1] if class_name else None
        expected_native = {entry["name"] + " 1.0": entry["class"] for entry in fixture["nativeTypes"]}
        check("full-native-class-metadata", native == expected_native, {"expected": expected_native, "actual": native})
        root = Path(arguments.qml_root).resolve().parent
        layout = json.loads((root / "share/gxde-gxtk7-cross/layout.json").read_text(encoding="utf-8"))
        check("installed-sdk-schema", layout.get("schema") == "gxde.gxtk7-cross.layout.v1", str(root))
        roles = {"plugin", "backing", "bernese"}
        images = [entry for entry in layout["files"] if entry["role"] in roles]
        check("complete-installed-images", len(images) == 3 and {item["role"] for item in images} == roles,
              "Expected one QML plugin, one backing image and one Bernese library")
        libraries = []
        for entry in images:
            path = (root / entry["path"]).resolve(strict=True)
            if not path.is_relative_to(root) or not path.is_file():
                raise ValueError(f"Image outside SDK: {path}")
            digest = sha256(path)
            size = path.stat().st_size
            role = entry["role"]
            check("installed-image-" + role, digest == entry["sha256"] and size == entry["bytes"], str(path))
            if role == "plugin":
                check("declared-plugin-file-present", path.parent == directory and bool(metadata.get("plugin"))
                      and metadata["plugin"] in path.name, str(path))
            libraries.append({"role": role, "path": str(path), "sha256": digest, "bytes": size,
                              "binary": binary_kind(path), "evidence": "file-present; not loaded"})
        report["libraries"] = libraries
        check("binary-container-recognized", bool(libraries) and all(entry["binary"]["format"] != "unrecognized" for entry in libraries),
              "ELF/PE/Mach-O container metadata, not execution")
        report["qmlTypesDeclared"] = exports
        report["nativeClassesDeclared"] = native
    except (OSError, ValueError) as error:
        check("artifact-inspection", False, str(error))
    report["result"] = "fail" if any(check["status"] == "fail" for check in report["checks"]) else "pass"
    output = json.dumps(report, indent=2) + "\n"
    if arguments.evidence:
        arguments.evidence.parent.mkdir(parents=True, exist_ok=True)
        arguments.evidence.write_text(output, encoding="utf-8")
    sys.stdout.write(output)
    return int(report["result"] == "fail")


if __name__ == "__main__":
    sys.exit(main())
