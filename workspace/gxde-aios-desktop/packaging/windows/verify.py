#!/usr/bin/env python3
"""Audit a relocated x64 Windows desktop directory without Qt, PATH searches or a GUI.

    python -B packaging/windows/verify.py "Moved Release"

A passing result verifies the on-disk layout and PE dependencies, not a Windows launch.
"""
import argparse
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
from pe import audit_pe
from qt_layout import audit_qt


def verify(root):
    return {"status": "passed", "platform": "Windows x64", "appLaunched": False,
            "qt": audit_qt(root), "pe": audit_pe(root)}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.directory), ensure_ascii=False, indent=2))
    except (OSError, ValueError) as error:
        parser.exit(1, f"Windows deployment verification: {error}\n")


if __name__ == "__main__":
    main()
