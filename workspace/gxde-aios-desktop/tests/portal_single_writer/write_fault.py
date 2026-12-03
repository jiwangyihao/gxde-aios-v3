#!/usr/bin/env python3
"""Bounded, capless private-directory write fault; never edits Portal bytes or replies."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

from released_geometry import capabilities, save


def check(ok):
    if not ok:
        raise RuntimeError("private write boundary rejected")




def emit(**row):
    print(json.dumps(dict(ok=True, **row)), flush=True)


def fingerprint(path):
    stat = path.stat()
    return dict(sha256=hashlib.sha256(path.read_bytes()).hexdigest(), byteLength=stat.st_size,
                inode=stat.st_ino, mtimeNs=stat.st_mtime_ns)


def main():
    target = directory_fd = None
    before = directory = original_mode = None

    def restore():
        nonlocal target, directory_fd
        os.fchmod(directory_fd, original_mode)
        restored = os.fstat(directory_fd)
        check(stat.S_IMODE(restored.st_mode) == original_mode)
        check((restored.st_dev, restored.st_ino, restored.st_uid)
              == (directory["device"], directory["inode"], directory["uid"]))
        check(target.parent.stat().st_ino == restored.st_ino and fingerprint(target) == before)
        receipt = dict(restored=True, original=before, directory=directory, restoredMode=original_mode)
        os.close(directory_fd)
        target = directory_fd = None
        save(Path("/mnt/evidence/write-fault-restored.json"), receipt)
        return receipt

    try:
        for name in ("user", "mnt", "net", "pid"):
            check(os.readlink("/proc/self/ns/" + name) != os.environ["W3_OUTER_" + name.upper()])
        check(os.environ["M9_LANE"] == "/mnt" and os.environ["DSH_HOME"] == "/mnt/profile/dsh")
        check(capabilities(os.getpid()) == {"CapInh": 0, "CapPrm": 0, "CapEff": 0, "CapAmb": 0, "NoNewPrivs": 1})
        emit(ready=True, pid=os.getpid())
        while True:
            raw = sys.stdin.buffer.readline(1025)
            if not raw:
                return 0  # The finally block also restores on driver death/EOF.
            check(len(raw) <= 1024 and raw.endswith(b"\n"))
            command = json.loads(raw)
            if command == {"op": "quit"}:
                check(target is None)
                emit(bye=True)
                return 0
            if command == {"op": "restore"}:
                check(target is not None)
                emit(**restore())
                continue
            check(set(command) == {"op", "path"} and command["op"] == "read-only" and target is None)
            path = Path(command["path"])
            check(re.fullmatch(r"/mnt/profile/dsh/gxde/portal/hosts/[0-9a-f]{64}/index\.json", str(path)))
            check(path.resolve(strict=True) == path and path.is_file() and path.stat().st_uid == os.getuid())
            for parent in path.parents:
                check(not parent.is_symlink())
            before = fingerprint(path)
            info = path.parent.stat()
            original_mode = stat.S_IMODE(info.st_mode)
            check(info.st_uid == os.getuid() and original_mode & stat.S_IWUSR)
            directory = dict(path=str(path.parent), device=info.st_dev, inode=info.st_ino,
                             uid=info.st_uid, originalMode=original_mode)
            save(Path("/mnt/evidence/write-fault-before.json"), dict(path=str(path), original=before, directory=directory))
            directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            opened = os.fstat(directory_fd)
            check((opened.st_dev, opened.st_ino, opened.st_uid, stat.S_IMODE(opened.st_mode))
                  == (info.st_dev, info.st_ino, info.st_uid, original_mode))
            refused_mode = original_mode & ~0o222
            target = path
            os.fchmod(directory_fd, refused_mode)
            check(stat.S_IMODE(os.fstat(directory_fd).st_mode) == refused_mode)
            check(fingerprint(path) == before)
            # Capless DSH must obey these mode bits when creating its atomic-write
            # temporary. Existing index/CAS reads remain available; no reply is forged.
            emit(readOnly=True, path=str(path), original=before, directory=directory, refusedMode=refused_mode,
                 failureBoundary="mode-bit-unwritable-service-directory")
    except Exception as error:
        print(json.dumps({"ok": False, "error": "PRIVATE_WRITE_FAULT_FAILURE",
                          "type": type(error).__name__, "errno": getattr(error, "errno", None)}), flush=True)
        return 1
    finally:
        if target is not None:
            restore()
        elif directory_fd is not None:
            os.close(directory_fd)


if __name__ == "__main__":
    sys.exit(main())
