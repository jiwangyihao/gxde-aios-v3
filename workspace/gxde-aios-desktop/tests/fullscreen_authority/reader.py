#!/usr/bin/python3
"""Finite, read-only physical work for the native F052 bash job."""
import hashlib
import json
import os
import stat
import sys
import time

TARGET = "/input/note.txt"
WORK = "/tmp/f052-host/workspace"
RELEASE = WORK + "/f052-release"
MAX_SECONDS = 120


def bounded_file(path, limit):
    descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
    with os.fdopen(descriptor, "rb") as source:
        info = os.fstat(source.fileno())
        data = source.read(limit + 1)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or not 0 < len(data) <= limit:
        raise RuntimeError("F052_READER_FILE")
    return info, data


def main():
    if sys.argv[1:] or os.getcwd() != WORK or not os.environ.get("DSH_SESSION_ID"):
        raise RuntimeError("F052_READER_SCOPE")
    with open("/proc/self/stat", encoding="ascii") as source:
        start_ticks = source.read().rsplit(")", 1)[1].split()[19]
    identity = {
        "pid": os.getpid(), "parentPid": os.getppid(), "startTimeTicks": start_ticks,
        "sessionId": os.environ["DSH_SESSION_ID"],
        **{kind + "Namespace": os.readlink("/proc/self/ns/" + kind) for kind in ("pid", "mnt", "net")},
    }
    started = time.monotonic()
    sequence = 0
    while time.monotonic() - started < MAX_SECONDS:
        began = time.monotonic_ns()
        info, data = bounded_file(TARGET, 4096)
        if not os.statvfs(TARGET).f_flag & os.ST_RDONLY:
            raise RuntimeError("F052_READER_WRITABLE_INPUT")
        row = {
            "kind": "read", "sequence": sequence, **identity, "path": TARGET,
            "device": str(info.st_dev), "inode": str(info.st_ino), "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(), "readOnly": True,
            "began": str(began), "ended": str(time.monotonic_ns()),
        }
        print(json.dumps(row, separators=(",", ":")), flush=True)
        sequence += 1
        try:
            release_info, release = bounded_file(RELEASE, 128)
        except FileNotFoundError:
            time.sleep(0.25)
            continue
        if stat.S_IMODE(release_info.st_mode) != 0o600 or not release.startswith(b"F052 "):
            raise RuntimeError("F052_READER_RELEASE")
        print(json.dumps({"kind": "done", **identity, "reads": sequence,
                          "sha256": row["sha256"], "releaseSha256": hashlib.sha256(release).hexdigest()},
                         separators=(",", ":")), flush=True)
        return
    raise RuntimeError("F052_READER_TIMEOUT")


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        # No paths, environment, input bytes or exception payloads on failure.
        sys.stderr.write("F052_READER_FAILED\n")
        sys.exit(1)
