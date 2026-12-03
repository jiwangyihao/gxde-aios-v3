#!/usr/bin/env python3
"""Compare completed independent high-DPI scenes, without opening X11 or DSH."""
import hashlib
import json
from pathlib import Path
import sys

SCENES = ("edge", "roomy", "limited")


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def main():
    root = Path(sys.argv[1])
    report = {"test": "released-portal-scene-comparison", "status": "failed", "scenes": {}}
    try:
        hashes = set()
        for scene in SCENES:
            result = json.loads((root / scene / "result.json").read_bytes())
            require(result["status"] == "passed", "At least one independent scene failed")
            require((root / scene / "launcher.exit").read_text().strip() == "0", "A scene process did not exit cleanly")
            supervision = json.loads((root / scene / "supervisor.json").read_bytes())
            unprivileged = {"CapInh": 0, "CapPrm": 0, "CapEff": 0, "CapAmb": 0, "NoNewPrivs": 1}
            require(supervision["status"] == "passed" and supervision["exitCode"] == 0,
                    "Private controller/supervisor lifecycle failed")
            require(supervision["supervisor"]["capabilities"] == unprivileged,
                    "The deadline supervisor retained capabilities")
            require(supervision["supervisor"]["threads"] and all(row["capabilities"] == unprivileged
                    for row in supervision["supervisor"]["threads"]), "A supervisor thread retained privileges")
            require(supervision["controller"]["capabilities"] == unprivileged,
                    "Private write-fault controller retained privileges")
            actors = supervision["children"]
            require(len(actors) == 3 and all(row["capabilities"] == unprivileged for row in actors)
                    and any(row["argv"][0] == "dbus-daemon" for row in actors),
                    "Private controller/session bus/driver privileges were not attested")
            captures = {row["phase"]: row for row in result["captures"]}
            before, after = captures["initial-empty"], captures["first-png"]
            sample = hashlib.sha256((root / scene / "submitted-original.png").read_bytes()).hexdigest()
            hashes.add(sample)
            require(before["qtPid"] == after["qtPid"] == result["window"]["pid"]
                    and before["xid"] == after["xid"] == result["window"]["xid"], "Geometry replaced the native Portal")
            require(all(row["frameFits"] for row in result["captures"]), "An observed native frame escaped its work area")
            require(all(row["currentScreen"]["dpr"] == 1.75 for row in result["captures"]), "A scene changed actual Qt DPR")
            require(result["scope"]["successfulBusinessMutations"] == 2
                    and result["scope"]["refusedBusinessMutations"] == 1
                    and result["scope"]["cancelBusinessMutations"] == 0, "The scenes did not exercise identical authority outcomes")
            require(result["noLocalBusinessWrites"]["legacyBusinessWrites"] == 0, "A scene used local business storage")
            report["scenes"][scene] = {
                "result": scene + "/result.json", "sourcePngSha256": sample,
                "supervisor": scene + "/supervisor.json",
                "pid": result["window"]["pid"], "xid": result["window"]["xid"],
                "initialFrame": before["frame"], "imageFrame": after["frame"],
                "initialLogicalClient": before["qtLogicalClient"], "imageLogicalClient": after["qtLogicalClient"],
                "workarea": after["workarea"], "currentScreen": after["currentScreen"],
                "imageSelected": after["checked"], "scope": result["checkpoints"][1]["scope"],
                "factory": result["factory"], "successSecondsSinceCancel": result["successSecondsSinceCancel"],
            }
        require(len(hashes) == 1, "Scene comparisons used different PNG bytes")
        edge, roomy, limited = (report["scenes"][name] for name in SCENES)
        require(edge["workarea"] == roomy["workarea"], "Edge and roomy scenes used different available screens")
        require(limited["workarea"][:2] == edge["workarea"][:2]
                and limited["workarea"][2] == edge["workarea"][2]
                and limited["workarea"][3] < edge["workarea"][3], "Limited scene did not independently constrain height")
        require(roomy["initialLogicalClient"][:2] == roomy["imageLogicalClient"][:2], "Roomy growth changed the logical origin")
        require(edge["imageFrame"][1] < edge["initialFrame"][1], "Edge growth did not avoid the work-area bottom")
        require(limited["factory"]["physicalWheel"] and limited["factory"]["toggledBothWays"], "Limited content was not physically scrolled and operated")
        require(edge["imageSelected"] == roomy["imageSelected"] == limited["imageSelected"], "Scene geometry changed the selected input")
        report.update(status="passed", scope="Independent private namespaces; PID/XID identify actors only within their own scene. No style signoff.")
    except Exception as error:
        report["error"] = str(error) if isinstance(error, AssertionError) else "A complete scene artifact is missing or invalid"
    (root / "comparison.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print("PASS" if report["status"] == "passed" else "FAIL", "released Portal scene comparison", flush=True)
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
