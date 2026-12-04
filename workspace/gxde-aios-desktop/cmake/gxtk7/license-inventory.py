#!/usr/bin/env python3
"""Enumerate the locked Linux GXTK7/Bernese source rights without building them."""

import argparse
import collections
import fnmatch
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
ASSETS = "src/style/qml/gxde/assets/"
QML = "src/style/qml/gxde/"
QWK = "libs/qwindowkit/"
BINARY_KINDS = {"embedded-qml", "embedded-image", "compiled-native", "generated-protocol-input"}


def git(source, *args):
    return subprocess.check_output(["git", "-C", str(source), *args])


def read_sources(root, policy):
    """Validate both Git identities and bytes actually available to the build."""
    trees = {}
    for name, pin in policy["pins"].items():
        source = root / name
        actual_tree = git(source, "rev-parse", pin["commit"] + "^{tree}").decode().strip()
        if actual_tree != pin["tree"]:
            raise ValueError(f"{name}: tree differs from audited policy")
        files = {}
        for item in git(source, "ls-tree", "-rz", pin["commit"]).split(b"\0"):
            if not item:
                continue
            metadata, encoded_path = item.split(b"\t", 1)
            mode, kind, oid = metadata.decode().split()
            path = encoded_path.decode()
            candidate = source / path
            if kind != "blob" or mode not in {"100644", "100755"} or candidate.is_symlink():
                raise ValueError(f"{name}/{path}: unsupported or changed file identity")
            data = candidate.read_bytes()
            digest = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0")
            digest.update(data)
            if digest.hexdigest() != oid:
                raise ValueError(f"{name}/{path}: working bytes differ from pinned Git blob")
            files[path] = {"blob": oid, "mode": mode, "data": data,
                           "sha256": hashlib.sha256(data).hexdigest(),
                           "text": data.decode("utf-8", errors="replace")}
        trees[name] = files
    # GLOB_RECURSE also sees untracked/ignored images. Never silently approve those.
    actual_assets = {p.relative_to(root / "GXTK7").as_posix()
                     for p in (root / "GXTK7" / ASSETS).rglob("*")
                     if p.suffix in {".png", ".svg"}}
    expected_assets = {p for p in trees["GXTK7"] if p.startswith(ASSETS)}
    if actual_assets != expected_assets:
        raise ValueError("GXTK7: runtime image glob differs from audited tracked resources")
    for name, paths in policy["native_inputs"].items():
        missing = set(paths) - trees[name].keys()
        if missing:
            raise ValueError(f"{name}: missing reviewed native inputs: {sorted(missing)}")
    for rule in policy["license_rules"]:
        for pattern in rule["paths"]:
            if not any(fnmatch.fnmatchcase(p, pattern) for p in trees[rule["source"]]):
                raise ValueError(f"License rule matches no file: {rule['source']}/{pattern}")
    return trees


def notice(path, text):
    """Return the original leading notice, or a protocol's explicit copyright."""
    if path.startswith("src/window_effects/protocols/"):
        match = re.search(r"<copyright>.*?</copyright>", text, re.S)
        return match.group() if match else ""
    text = text.lstrip("\ufeff")
    if text.startswith("/*"):
        end = text.find("*/")
        return text[:end + 2] if end >= 0 else ""
    prefix = next((p for p in ("//", "#", "%") if text.startswith(p)), None)
    if prefix is None:
        return ""
    lines = []
    for line in text.splitlines():
        if line.startswith(prefix) or not line.strip():
            lines.append(line)
        else:
            break
    return "\n".join(lines).rstrip()


def copyrights(text):
    result = []
    continuation = False
    for line in text.splitlines():
        clean = line.lstrip(" /#*%\t\ufeff")
        match = re.match(r"(?:SPDX-FileCopyrightText:|Copyright(?:\s|:))(.+)", clean, re.I)
        if match:
            result.append(match.group(1).strip())
            continuation = True
        elif continuation and re.match(r"\d{4}\b", clean):
            result.append(clean)
        else:
            continuation = False
    return list(dict.fromkeys(result))


def evidence(name, spec, path, trees, policy):
    spec = path if spec == "@self" else spec
    file, _, lines = spec.partition(":")
    pin = policy["pins"][name]
    base = pin["repository"].removesuffix(".git")
    url = f"{base}/blob/{pin['commit']}/{quote(file)}"
    if lines:
        url += "#L" + lines.replace("-", "-L")
    return {"path": file, "git_blob": trees[name][file]["blob"], "lines": lines or None,
            "url": url}


def usage(name, path, qt, policy):
    if name == "GXTK7" and path.startswith(ASSETS):
        return "embedded-image", "All PNG/SVG assets enter gxde_style_plugin's Qt resources, even if unused."
    if name == "GXTK7" and path.startswith(QML) and path.endswith(".qml"):
        if path == QML + "RectangularShadow.qml" and qt >= (6, 9):
            return "excluded-qt-compatibility", "CMake includes this compatibility type only with Qt < 6.9."
        return "embedded-qml", "QML source/resources and compiled QML belong to QtQuick.Controls.Gxde."
    if name == "gxde-bernese" and path.startswith("src/window_effects/protocols/"):
        return "generated-protocol-input", "wayland-scanner client-header/private-code outputs compile into Bernese on Linux, including X11 sessions."
    if path in policy["native_inputs"][name]:
        if path.endswith((".cc", ".cpp")):
            target = "libgxde-bernese-qt6" if name == "gxde-bernese" else "gxde_style_plugin"
            return "compiled-native", f"Selected native input to {target}; QWindowKit Core/Quick is static, Bernese is shared."
        return "native-build-header", "Source/build input; not a raw runtime resource. Public Bernese headers also install in the SDK."
    if path.startswith(("examples/", QWK + "examples/")):
        return "excluded-example", "Examples disabled; do not stage executable/resource directories into the product."
    if path.startswith(("tests/", QWK + "tests/")):
        return "excluded-test", "Tests disabled for this SDK profile."
    if path.startswith("docs/man/") and name == "gxde-bernese":
        return "sdk-documentation", "Upstream unqualified install includes man3 pages (Documentation component); runtime package need not include them."
    if path.startswith(("docs/", QWK + "docs/")) or path.endswith(".md"):
        return "excluded-documentation", "Not embedded or required by the runtime; foreign documentation has separate rights."
    if path in {"COPYING", "LICENSE", "debian/copyright", QWK + "LICENSE"}:
        return "legal-material", "Preserve original legal material; downstream notice bundle supplies the required copies."
    if path.endswith(("CMakeLists.txt", ".cmake", ".cmake.in", ".pc.in")):
        return "source-build-support", "Build/configuration source, not runtime artwork; some support functions/disabled subdirectories are not invoked."
    if path.startswith(("src/", QWK + "src/")):
        return "excluded-native-source", "Not selected by the reviewed Linux Core/Quick/Bernese targets (other platform, optional module, or unused helper)."
    return "repository-only", "Repository, packaging or developer input; not embedded in the runtime targets."


def inventory(trees, policy, qt):
    records = []
    blockers = []
    for name, files in trees.items():
        for path, entry in sorted(files.items()):
            matching = [rule for rule in policy["license_rules"]
                        if rule["source"] == name
                        and any(fnmatch.fnmatchcase(path, p) for p in rule["paths"])]
            rule = matching[-1]
            grant = rule["license"]
            attribution = rule["copyright"][:]
            refs = [evidence(name, spec, path, trees, policy) for spec in rule["evidence"]]
            notes = [rule["note"]]
            original_notice = notice(path, entry["text"])
            spdx = re.search(r"SPDX-License-Identifier:\s*([^\r\n]+)", original_notice)
            declared = None
            if spdx:
                declared = spdx.group(1).strip(" */")
            elif ("either version 3" in original_notice
                  and re.search(r"any\s+(?:\*\s*)?later\s+(?:\*\s*)?version", original_notice)):
                declared = "GPL-3.0-or-later"
            if declared:
                grant = declared
                notes.append("The explicit file-header grant takes precedence over the directory default.")
                attribution = copyrights(original_notice)
            elif not attribution:
                attribution = copyrights(original_notice)
            if original_notice:
                start = entry["text"].find(original_notice)
                first = entry["text"][:start].count("\n") + 1
                last = first + original_notice.count("\n")
                refs.append(evidence(name, f"{path}:{first}-{last}", path, trees, policy))
            supplemental = []
            for key, extra in policy["external_evidence"].items():
                if name == "GXTK7" and path == extra.get("applies_to"):
                    grant += " AND " + extra["selected_license"]
                    attribution += extra["copyright"]
                    notes.append(extra["note"])
                    supplemental.append(key)
            category, selection_note = usage(name, path, qt, policy)
            binary = category in BINARY_KINDS
            if binary and "NOASSERTION" in grant:
                blockers.append(f"{name}/{path}: selected binary input lacks demonstrated complete grant")
            record = {
                "source": name, "path": path, "mode": entry["mode"],
                "git_blob": entry["blob"], "sha256": entry["sha256"],
                "license": grant, "file_header_license": declared,
                "copyright": list(dict.fromkeys(attribution)),
                "evidence": refs, "supplemental_evidence": supplemental,
                "usage": category, "binary_contribution": binary,
                "upstream_sdk_raw_install": (name == "gxde-bernese" and
                    (path in policy["bernese_public_headers"] or path == "LICENSE"
                     or path.startswith("docs/man/"))),
                "selection_note": selection_note, "rights_notes": notes,
            }
            if original_notice:
                record["original_notice_sha256"] = hashlib.sha256(original_notice.encode()).hexdigest()
            # Preserve copied-code citations without interpreting unrelated URLs as grants.
            if path.startswith(QWK + "src/"):
                record["upstream_code_links"] = sorted(set(re.findall(
                    r"https?://[^\s<>\"']+", entry["text"])))
            records.append(record)
    return records, blockers


def make_notices(trees, policy):
    sections = [
        "GXTK7 / GXDE Bernese — Linux redistribution notices\n",
        "These are original notices, not a new license grant. File/protocol notices override\n"
        "the broad Debian/project defaults quoted below. This bundle covers Linux runtime\n"
        "inputs and the Qt < 6.9 compatibility source; excluded examples/docs/art are not\n"
        "authorized by it. See RIGHTS.txt and license-policy.json for scope and obligations.\n",
    ]
    for name, pin in policy["pins"].items():
        sections.append(f"{name}: {pin['repository']}\nCommit: {pin['commit']}\nTree: {pin['tree']}\n")
        sections.append(f"--- Original {name}/debian/copyright ---\n" + trees[name]["debian/copyright"]["text"])
    groups = collections.defaultdict(list)
    for name, files in trees.items():
        for path, entry in sorted(files.items()):
            if (path in policy["native_inputs"][name]
                or (name == "GXTK7" and path.startswith(QML) and path.endswith(".qml"))
                or (name == "gxde-bernese" and path.startswith("src/window_effects/protocols/"))):
                original = notice(path, entry["text"])
                if not original:
                    raise ValueError(f"Selected input lacks original notice: {name}/{path}")
                groups[original].append(name + "/" + path)
    for original, paths in groups.items():
        sections.append("--- Original file notice ---\nFiles:\n" + "\n".join(paths) + "\n\n" + original + "\n")
    for key in ("qt", "xlib"):
        extra = policy["external_evidence"][key]
        sections.append(f"--- Additional original {key} notice ---\nApplies to: GXTK7/{extra['applies_to']}\n"
                        f"Source: {extra['url']}\nSource SHA-256: {extra['sha256']}\n"
                        f"{extra['note']}\n\n{extra['notice']}")
    sections.append("Full license texts accompanying these notices: GPL-3.0.txt, Apache-2.0.txt, LGPL-2.1.txt.\n"
                    "Preserve the GPL and LGPL corresponding-source/relinking obligations as applicable;\n"
                    "shipping notices or a source URL alone does not discharge those obligations.\n")
    return "\n".join(sections)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, required=True,
                        help="Directory containing the unchanged GXTK7 and gxde-bernese Git checkouts")
    parser.add_argument("--qt-version", default="6.10.2", help="Actual SDK version (default: reviewed 6.10.2)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--audit", action="store_true", help="Check manifest/notice integrity; emit compact counts")
    mode.add_argument("--notices", action="store_true", help="Emit original notice bundle instead of manifest")
    args = parser.parse_args()
    if not re.fullmatch(r"6\.\d+(?:\.\d+)?", args.qt_version):
        parser.error("only Linux Qt6 profiles are reviewed; use a numeric version")
    qt = tuple(int(x) for x in args.qt_version.split(".")[:2])
    policy = json.loads((HERE / "license-policy.json").read_text())
    if policy["pins"] != json.loads((HERE / "sources.json").read_text()):
        raise ValueError("sources.json changed: re-audit rights before accepting new pins")
    trees = read_sources(args.sources, policy)
    for filename, origin in policy["notice_files"].items():
        if hashlib.sha256((HERE / "licenses" / filename).read_bytes()).hexdigest() != origin["sha256"]:
            raise ValueError(f"Bundled original license changed: {filename}")
    notices = make_notices(trees, policy)
    if (HERE / "licenses" / "UPSTREAM-NOTICES.txt").read_text() != notices:
        raise ValueError("Bundled notices differ from the reviewed source notices")
    records, blockers = inventory(trees, policy, qt)
    counts = dict(collections.Counter(record["usage"] for record in records))
    profile = dict(policy["profile"], qt_version=args.qt_version)
    if args.notices:
        sys.stdout.write(notices)
    elif args.audit:
        print(json.dumps({"profile": profile, "files": len(records), "by_usage": counts,
                          "unresolved_excluded_files": sum("NOASSERTION" in r["license"] for r in records),
                          "binary_rights_blockers": blockers}, indent=2, ensure_ascii=False))
    else:
        json.dump({"schema": 1, "semantics": policy["inventory_semantics"],
                   "pins": policy["pins"], "profile": profile,
                   "build_evidence": policy["build_evidence"],
                   "external_evidence": policy["external_evidence"],
                   "outside_tree": policy["outside_tree"],
                   "required_notice_files": {**policy["notice_files"],
                       "UPSTREAM-NOTICES.txt": {
                           "sha256": hashlib.sha256(notices.encode()).hexdigest(),
                           "sources": "Original notices reproduced by --notices; see per-file evidence"}},
                   "binary_rights_blockers": blockers, "files": records},
                  sys.stdout, indent=2, ensure_ascii=False)
        sys.stdout.write("\n")
    return 1 if blockers else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"license inventory: {error}", file=sys.stderr)
        sys.exit(2)
