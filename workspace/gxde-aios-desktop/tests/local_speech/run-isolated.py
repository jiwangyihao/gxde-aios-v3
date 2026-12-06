#!/usr/bin/env python3
"""Run only tst_local_speech on a device-free, private X11/DBus/loopback seat."""

import argparse
import json
import os
from pathlib import Path
import select
import shutil
import signal
import subprocess
import sys
import tempfile


def required_file(path):
    value = Path(path).resolve(strict=True)
    if not value.is_file():
        raise ValueError("Expected a regular dependency file")
    return value


def stop_and_join(process):
    if process is None:
        return
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)
    else:
        process.wait()


def inside(config_path):
    config = json.loads(Path(config_path).read_text())
    root = Path(config["root"])
    for name, previous in config["outer_namespaces"].items():
        if os.readlink(f"/proc/self/ns/{name}") == previous:
            raise RuntimeError("Refusing a non-isolated namespace")
    if Path("/dev/snd").exists():
        raise RuntimeError("Refusing a seat with physical audio devices")

    directories = {
        "HOME": "home", "USERPROFILE": "home", "XDG_CONFIG_HOME": "config",
        "XDG_DATA_HOME": "data", "XDG_STATE_HOME": "state", "XDG_CACHE_HOME": "cache",
        "XDG_RUNTIME_DIR": "run", "TMPDIR": "tmp", "DSH_HOME": "dsh", "DSH_AGENTS_HOME": "agents",
    }
    env = {key: str(root / name) for key, name in directories.items()}
    for name in set(directories.values()):
        (root / name).mkdir(mode=0o700)
    (root / "bin").mkdir(mode=0o700)
    (root / "bin" / "ffplay").symlink_to(config["ffplay"])
    env.update({
        "PATH": str(root / "bin"),
        "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "CI": "true",
        "XDG_CURRENT_DESKTOP": "GXDE-F044-PRIVATE",
        "QT_QPA_PLATFORM": "xcb", "QT_QUICK_BACKEND": "software",
        "QT_QUICK_CONTROLS_STYLE": "Fusion", "QT_SCALE_FACTOR": "1",
        "SDL_AUDIODRIVER": "disk", "SDL_VIDEODRIVER": "dummy", "SDL_DISKAUDIODELAY": "20",
        "SDL_DISKAUDIOFILE": str(root / "unexpected-start.pcm"),
        "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=/run/no-f044-system-bus",
        "OTEL_SDK_DISABLED": "true", "DSH_TELEMETRY_DISABLED": "1",
        "GXDE_PORTAL_TEST_RUNTIME": config["runtime"],
        "GXDE_SPEECH_TEST_ROOT": str(root), "GXDE_SPEECH_TEST_FFPLAY": config["ffplay"],
    })
    for name, previous in config["outer_namespaces"].items():
        env[f"GXDE_SPEECH_OUTER_{name.upper()}"] = previous
    if config["qml_import"]:
        env["QML_IMPORT_PATH"] = os.pathsep.join(config["qml_import"])
    if config["library_path"]:
        env["LD_LIBRARY_PATH"] = os.pathsep.join(config["library_path"])

    # No DISPLAY, bus, audio service, profile or loader environment is inherited.
    # Xvfb's displayfd reports readiness; its sockets exist only in this mount/net
    # namespace. -ac cannot expose this seat to the outer machine.
    reader, writer = os.pipe()
    xvfb = test = None
    try:
        with (root / "xvfb.stdout").open("wb") as out, (root / "xvfb.stderr").open("wb") as err:
            try:
                xvfb = subprocess.Popen(
                    [config["xvfb"], "-displayfd", str(writer), "-screen", "0", "1600x1100x24",
                     "-dpi", "96", "-nolisten", "tcp", "-noreset", "-ac"],
                    env=env, cwd=root, pass_fds=(writer,), stdout=out, stderr=err,
                )
            finally:
                os.close(writer)
            if not select.select([reader], [], [], 8)[0]:
                raise RuntimeError("Private Xvfb did not become ready")
            number = os.read(reader, 64).decode("ascii").strip()
            if not number.isdecimal():
                raise RuntimeError("Private Xvfb did not supply a display number")
            env["DISPLAY"] = ":" + number
            # dbus-run-session creates and reaps its own bus. The Qt process owns
            # both the genuine Host fixture and the separately reaped reference.
            test = subprocess.Popen(
                [config["dbus_run_session"], "--dbus-daemon=" + config["dbus_daemon"],
                 "--config-file=" + str(root / "session.conf"), "--", config["binary"], *config["test_args"]],
                env=env, cwd=root, start_new_session=True,
            )
            try:
                return test.wait(timeout=120)
            except subprocess.TimeoutExpired:
                # Only this runner's new session, never a desktop-wide signal.
                os.killpg(test.pid, signal.SIGTERM)
                try:
                    test.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(test.pid, signal.SIGKILL)
                    test.wait(timeout=3)
                raise RuntimeError("The isolated speech target exceeded its 120-second deadline")
    finally:
        os.close(reader)
        stop_and_join(test)
        stop_and_join(xvfb)


def outer(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, help="Built tst_local_speech executable")
    parser.add_argument("--runtime", required=True, help="Installed Host payload or dev plugins tree with real Portal packages and pinned Node")
    parser.add_argument("--evidence-dir", required=True, help="Private evidence parent (created 0700 if absent); each run creates a new private child")
    parser.add_argument("--dependency-root", action="append", default=[], help="Additional read-only SDK/build/dependency tree; repeat as needed")
    parser.add_argument("--qml-import", action="append", default=[], help="Qt/GXTK QML import directory; repeat for multiple roots")
    parser.add_argument("--library-path", action="append", default=[], help="Explicit trusted SDK library directory; never inherited")
    parser.add_argument("test_args", nargs=argparse.REMAINDER, help="Arguments after -- are passed to QtTest")
    args = parser.parse_args(argv)
    binary = required_file(args.binary)
    if not os.access(binary, os.X_OK):
        raise ValueError("The supplied Qt test binary is not executable")
    runtime = Path(args.runtime).resolve(strict=True)
    required_file(runtime / "node_modules/node/bin/node")
    evidence = Path(args.evidence_dir).resolve()
    evidence.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not evidence.is_dir() or evidence.stat().st_mode & 0o077:
        raise ValueError("The evidence parent must have private permissions; existing permissions are never changed")

    programs = {}
    # Fixed system search path: never accept a caller's wrapper/mock executable.
    for name in ("bwrap", "Xvfb", "dbus-run-session", "dbus-daemon", "ffplay"):
        found = shutil.which(name, path="/usr/bin:/bin")
        if found is None:
            print(json.dumps({"status": "skip", "missing_dependency": name}))
            return 77
        programs[name] = str(Path(found).resolve(strict=True))
    with open(programs["ffplay"], "rb") as executable:
        if executable.read(4) != b"\x7fELF":
            raise ValueError("Installed FFplay must be an ELF executable, never a command wrapper")

    imports = [str(Path(path).resolve(strict=True)) for path in args.qml_import]
    libraries = [str(Path(path).resolve(strict=True)) for path in args.library_path]
    script = Path(__file__).resolve(strict=True)
    fixture_source = required_file(script.parents[3] / "gxde-aios-plugins/packages/portal/test/qt-staging-client-host.mjs")
    roots = {binary.parent, runtime, script.parent}
    roots.add((runtime / "node_modules").resolve(strict=True))
    roots.update(Path(path).resolve(strict=True) for path in args.dependency_root)
    roots.update(Path(path) for path in imports + libraries)
    if any(path in (Path("/"), Path("/root"), Path("/home"), Path("/dev"), Path("/run")) for path in roots):
        raise ValueError("Only explicit dependency trees may be mounted")
    mounts = []
    for path in sorted(roots, key=lambda value: len(value.parts)):
        if not path.is_dir():
            raise ValueError("Every dependency root must be a directory")
        if path.is_relative_to(Path("/usr")):
            continue
        if not any(path.is_relative_to(existing) for existing in mounts):
            mounts.append(path)

    root = Path(tempfile.mkdtemp(prefix="local-speech-", dir=evidence))
    # Give Node a real module location in a fresh fixture tree, not a symlink
    # to the checkout script whose module lookup would select checkout packages.
    fixture = root / "host-fixture"
    fixture_script = fixture / "packages/portal/test/qt-staging-client-host.mjs"
    fixture_script.parent.mkdir(mode=0o700, parents=True)
    (fixture / "node_modules").symlink_to(runtime / "node_modules", target_is_directory=True)
    private_etc = root / "system"
    private_etc.mkdir(mode=0o700)
    accounts = {0: 0, os.getuid(): os.getgid()}
    system_files = {
        "passwd": "".join(f"f044-{uid}:x:{uid}:{gid}:Private test:{root / 'home'}:/bin/false\n"
                          for uid, gid in accounts.items()),
        "group": "".join(f"f044-{gid}:x:{gid}:\n" for gid in set(accounts.values())),
        "nsswitch.conf": "passwd: files\ngroup: files\nhosts: files\n",
        "hosts": "127.0.0.1 localhost\n::1 localhost\n",
        "resolv.conf": "",
        "machine-id": os.urandom(16).hex() + "\n",
    }
    for name, content in system_files.items():
        (private_etc / name).write_text(content)
    system_mounts = [path for path in (Path("/etc/ld.so.cache"), Path("/etc/fonts")) if path.exists()]
    for path in system_mounts:
        mountpoint = private_etc / path.name
        if path.is_dir():
            mountpoint.mkdir(mode=0o700)
        else:
            mountpoint.touch(mode=0o600)
    # No host account files or session activation directories are exposed.
    (root / "session.conf").write_text(
        '<busconfig><type>session</type><listen>unix:tmpdir=/run</listen><auth>EXTERNAL</auth>'
        '<policy context="default"><allow send_destination="*" eavesdrop="true"/>'
        '<allow eavesdrop="true"/><allow own="*"/></policy></busconfig>\n')
    test_args = args.test_args
    if test_args[:1] == ["--"]:
        test_args = test_args[1:]
    config = {
        "root": str(root), "binary": str(binary), "runtime": str(fixture),
        "ffplay": programs["ffplay"], "xvfb": programs["Xvfb"],
        "dbus_run_session": programs["dbus-run-session"],
        "dbus_daemon": programs["dbus-daemon"],
        "qml_import": imports, "library_path": libraries, "test_args": test_args,
        "outer_namespaces": {name: os.readlink(f"/proc/self/ns/{name}") for name in ("net", "mnt", "pid")},
    }
    config_path = root / "runner.json"
    config_path.write_text(json.dumps(config, indent=2) + "\n")
    command = [
        programs["bwrap"], "--die-with-parent", "--new-session", "--unshare-all", "--clearenv",
        "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
        "--symlink", "usr/sbin", "/sbin", "--symlink", "usr/lib", "/lib",
        "--symlink", "usr/lib64", "/lib64", "--ro-bind", str(private_etc), "/etc",
        "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/dev/shm", "--tmpfs", "/tmp", "--tmpfs", "/run",
    ]
    for path in system_mounts:
        command += ["--ro-bind", str(path), str(path)]
    for path in mounts:
        command += ["--ro-bind", str(path), str(path)]
    command += ["--bind", str(root), str(root),
                "--ro-bind", str(fixture_source), str(fixture_script), "--chdir", str(root),
                "--setenv", "LANG", "C.UTF-8", "--", "/usr/bin/python3", "-B", str(script), "--inside", str(config_path)]
    with (root / "test.log").open("wb") as log:
        result = subprocess.run(command, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
    report = {"exit_code": result.returncode, "evidence": str(root), "log": "test.log"}
    (root / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    print("F044_RUN " + json.dumps(report))
    return result.returncode


def main():
    os.umask(0o077)
    try:
        if len(sys.argv) == 3 and sys.argv[1] == "--inside":
            return inside(sys.argv[2])
        return outer(sys.argv[1:])
    except (OSError, ValueError, RuntimeError) as error:
        # Paths and server launch capabilities never need to be printed to explain
        # missing prerequisites. Full Qt assertions remain in the private test log.
        print("F044_RUN failure: " + str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
