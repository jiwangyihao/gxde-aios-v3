"""Read the arm64 Mach-O load commands without loading or executing the image."""
from collections import deque
from dataclasses import dataclass
import hashlib
import mmap
import os
from pathlib import Path, PurePosixPath
import stat
import struct


ARM64 = 0x0100000C
MACOS_TARGET = 14 << 16  # Mach-O packed major.minor.patch
THIN = {b'\xcf\xfa\xed\xfe': ('<', 64), b'\xfe\xed\xfa\xcf': ('>', 64),
        b'\xce\xfa\xed\xfe': ('<', 32), b'\xfe\xed\xfa\xce': ('>', 32)}
FAT = {b'\xca\xfe\xba\xbe': ('>', False), b'\xbe\xba\xfe\xca': ('<', False),
       b'\xca\xfe\xba\xbf': ('>', True), b'\xbf\xba\xfe\xca': ('<', True)}
KINDS = {2: 'execute', 6: 'dylib', 8: 'bundle'}
# LC_LOAD_DYLIB, LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB, LC_LAZY_LOAD_DYLIB, LC_LOAD_UPWARD_DYLIB.
LOADS = {0xc, 0x80000018, 0x8000001f, 0x20, 0x80000023}
_LEGACY_IDENTIFIERS = (b'GxdeKitPlugin', b'GxdeKit\0', 'GxdeKit\0'.encode('utf-16le'))


@dataclass(frozen=True)
class Image:
    architectures: tuple
    kind: str
    minos: int
    install_id: str
    loads: tuple
    rpaths: tuple
    payload_sha256: str


def _arch(cpu, subtype):
    if cpu == ARM64:
        return {0: 'arm64', 1: 'arm64', 2: 'arm64e'}.get(subtype & 0xffffff, f'arm64-subtype-{subtype & 0xffffff}')
    return {0x01000007: 'x86_64', 7: 'i386', 12: 'arm'}.get(cpu, f'cpu-{cpu:#x}')


def version_string(packed):
    patch = packed & 255
    return f'{packed >> 16}.{packed >> 8 & 255}' + (f'.{patch}' if patch else '')


def _slices(data):
    magic = data[:4]
    if magic in THIN:
        if len(data) < 12:
            raise ValueError('truncated thin header')
        order = THIN[magic][0]
        cpu, subtype = struct.unpack_from(order + 'II', data, 4)
        return [(_arch(cpu, subtype), 0, len(data))]
    order, wide = FAT[magic]
    if len(data) < 8:
        raise ValueError('truncated fat header')
    count, = struct.unpack_from(order + 'I', data, 4)
    entry = struct.Struct(order + ('IIQQII' if wide else 'IIIII'))
    end = 8 + count * entry.size
    if not count or count > 64 or end > len(data):
        raise ValueError('invalid fat architecture table')
    result = []
    for i in range(count):
        cpu, sub, offset, size, align = entry.unpack_from(data, 8 + i * entry.size)[:5]
        if offset < end or size < 28 or offset + size > len(data) or align > 31 or offset % (1 << align):
            raise ValueError('invalid fat slice bounds or alignment')
        thin = THIN.get(data[offset:offset + 4])
        if thin is None or struct.unpack_from(thin[0] + 'II', data, offset + 4) != (cpu, sub):
            raise ValueError('fat architecture table disagrees with slice')
        result.append((_arch(cpu, sub), offset, size))
    spans = sorted((off, off + size) for _, off, size in result)
    if any(a[1] > b[0] for a, b in zip(spans, spans[1:])):
        raise ValueError('overlapping fat slices')
    return result


def _parse(data, fingerprint_payload):
    slices = _slices(data)
    archs = tuple(arch for arch, _, _ in slices)
    arm = [(off, size) for arch, off, size in slices if arch == 'arm64']
    if len(arm) != 1:
        raise ValueError('expected exactly one compatible arm64 slice; found ' + ', '.join(archs))
    off, size = arm[0]
    if data[off:off + 4] != b'\xcf\xfa\xed\xfe' or size < 32:
        raise ValueError('invalid arm64 Mach-O header')
    filetype, ncmds, cmdbytes = struct.unpack_from('<III', data, off + 12)
    pos = off + 32
    stop = pos + cmdbytes
    if filetype not in KINDS or stop > off + size or ncmds > cmdbytes // 8:
        raise ValueError('invalid image type or load command table')
    paths, deps, identifiers, targets = [], [], [], []
    payload = hashlib.sha256() if fingerprint_payload else None
    has_payload = False
    for _ in range(ncmds):
        if pos + 8 > stop:
            raise ValueError('missing load command header')
        cmd, length = struct.unpack_from('<II', data, pos)
        if length < 8 or length % 8 or pos + length > stop:
            raise ValueError('invalid load command length')
        if cmd in LOADS or cmd in (0xd, 0x8000001c, 0xe, 0x27):
            minimum = 24 if cmd in LOADS or cmd == 0xd else 12
            if length < minimum:
                raise ValueError('truncated path command')
            start, = struct.unpack_from('<I', data, pos + 8)
            if start < minimum or start >= length:
                raise ValueError('invalid load command string offset')
            zero = data.find(b'\0', pos + start, pos + length)
            if zero <= pos + start:
                raise ValueError('missing load command path or terminator')
            path = data[pos + start:zero].decode('utf-8')
            if cmd == 0x27 or (cmd == 0xe and path != '/usr/lib/dyld'):
                raise ValueError('unexpected embedded loader environment or custom dyld: ' + path)
            if cmd in LOADS:
                deps.append(path)
            elif cmd == 0xd:
                identifiers.append(path)
            elif cmd == 0x8000001c:
                paths.append(path)
        elif cmd == 0x19 and (filetype == 2 or fingerprint_payload):  # LC_SEGMENT_64
            if length < 72:
                raise ValueError('truncated segment command')
            sections, = struct.unpack_from('<I', data, pos + 64)
            if length != 72 + 80 * sections:
                raise ValueError('invalid segment section table')
            segment = data[pos + 8:pos + 24]
            vm, vsize, fileoff, filesize = struct.unpack_from('<4Q', data, pos + 24)
            for section in range(pos + 72, pos + length, 80):
                name = data[section:section + 16]
                owner = data[section + 16:section + 32]
                addr, count, start = struct.unpack_from('<QQI', data, section + 32)
                flags, = struct.unpack_from('<I', data, section + 64)
                if owner != segment or addr < vm or addr + count > vm + vsize:
                    raise ValueError('section does not belong to its segment')
                zero_fill = flags & 0xff in (1, 0xc, 0x12)
                if count and not zero_fill:
                    if (off + start < stop or fileoff + filesize > size
                            or not fileoff <= start <= fileoff + filesize - count):
                        raise ValueError('section payload is outside its Mach-O segment or slice')
                    # A managed main must not retain the replaced static style/plugin.
                    # Scan loaded data, not instructions, debug paths or bundled notices.
                    if (filetype == 2 and segment != b'__DWARF'.ljust(16, b'\0')
                            and not flags & 0x80000000
                            and any(data.find(token, off + start, off + start + count) >= 0
                                    for token in _LEGACY_IDENTIFIERS)):
                        raise ValueError('legacy GxdeKit implementation remains linked in the executable')
                if payload is not None:
                    # Bind section identity, shape and bytes, not editable load commands or
                    # __LINKEDIT signatures. install_name_tool/codesign leave these intact.
                    payload.update(owner + name + struct.pack('<QI', count, flags))
                    if count and not zero_fill:
                        with memoryview(data)[off + start:off + start + count] as view:
                            payload.update(view)
                        has_payload = True
        elif cmd == 0x32:  # LC_BUILD_VERSION
            if length < 24:
                raise ValueError('truncated build-version command')
            platform, minos, _, tools = struct.unpack_from('<4I', data, pos + 8)
            if length != 24 + tools * 8:
                raise ValueError('invalid build-version tool table')
            targets.append((platform, minos))
        elif cmd in (0x24, 0x25, 0x2f, 0x30):  # legacy OS-specific minimum version
            if length != 16:
                raise ValueError('invalid minimum-version command')
            targets.append((1 if cmd == 0x24 else -cmd, struct.unpack_from('<I', data, pos + 8)[0]))
        pos += length
    if pos != stop or len(identifiers) != int(filetype == 6):
        raise ValueError('inconsistent load command table or dylib ID')
    if len(targets) != 1 or targets[0][0] != 1 or not targets[0][1]:
        raise ValueError('arm64 slice must declare one nonzero macOS deployment version')
    if payload is not None and not has_payload:
        raise ValueError('native payload has no nonempty file-backed section')
    return Image(archs, KINDS[filetype], targets[0][1], identifiers[0] if identifiers else '', tuple(deps), tuple(paths),
                 payload.hexdigest() if payload is not None else '')


def inspect(path, *, fingerprint_payload=False):
    """Return None for resource/data files; a recognized but unusable Mach-O is an error."""
    with Path(path).open('rb') as stream:
        magic = stream.read(4)
        if magic not in THIN and magic not in FAT:
            return None
        try:
            with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
                return _parse(data, fingerprint_payload)
        except (ValueError, struct.error) as error:
            raise ValueError(f'{path}: {error}') from error


def check_upstream_member(name, path, upstream):
    """Reject loose or duplicated native components, including outside the managed Host."""
    leaf = name.casefold()
    if (leaf.startswith(('google chrome for testing', 'widevine', 'libwidevine'))
            or leaf in ('chromium.app', 'chrome', 'chrome-headless-shell', 'google chrome.app')
            or leaf == 'chromium' and not os.path.isdir(path)):
        role = 'chromium'
    elif leaf in ('dsh computer use.app', 'dsh-cua-native'):
        role = 'computerUse'
    else:
        return
    if role not in upstream or not Path(path).is_relative_to(upstream[role]):
        raise ValueError(f'unexpected {role} component outside the admitted application: {path}')


def bundle_images(contents, *, upstream=None):
    contents = Path(contents)
    if contents.is_symlink() or not contents.is_dir():
        raise ValueError('missing or non-local Contents directory')
    contents = contents.resolve(strict=True)
    images, directories = {}, {}
    def walk_error(error):
        raise error
    for base, children, files in os.walk(contents, followlinks=False, onerror=walk_error):
        parent = Path(base)
        edges = directories[parent] = []
        for name in children + files:
            item = parent / name
            if upstream is not None:
                check_upstream_member(name, item, upstream)
            mode = item.lstat().st_mode
            if stat.S_ISLNK(mode):
                if Path(os.readlink(item)).is_absolute():
                    raise ValueError(f'{item.relative_to(contents)}: absolute, non-relocatable symlink')
                try:
                    target = item.resolve(strict=True)
                except (OSError, RuntimeError) as error:
                    raise ValueError(f'{item.relative_to(contents)}: broken or cyclic symlink') from error
                if not target.is_relative_to(contents):
                    raise ValueError(f'{item.relative_to(contents)}: symlink leaves Contents')
                if target.is_dir():
                    edges.append(target)
                continue  # The physical target is visited by the normal directory walk.
            if stat.S_ISDIR(mode):
                edges.append(item)
            elif stat.S_ISREG(mode):
                image = inspect(item)
                if item.suffix == '.node' and (image is None or image.kind not in ('dylib', 'bundle')):
                    raise ValueError(f'{item.relative_to(contents)}: native addon is not an arm64 macOS loadable image')
                if image is not None:
                    images[item] = image
            else:
                raise ValueError(f'{item.relative_to(contents)}: unsupported file type')
    visited, pending = set(), set()
    def acyclic(item):
        if item in pending:
            raise ValueError(f'{item.relative_to(contents)}: directory link cycle')
        if item not in visited:
            pending.add(item)
            for child in directories[item]:
                acyclic(child)
            pending.remove(item); visited.add(item)
    acyclic(contents)
    return images


def _anchored(ref, loader, main):
    token, _, suffix = ref.partition('/')
    anchor = {'@loader_path': loader.parent, '@executable_path': main.parent}.get(token)
    if anchor is None or suffix.startswith('/'):
        raise ValueError(f'{loader.name}: not a loader-relative path: {ref}')
    return (anchor / suffix).resolve()


def _system(ref):
    return ref.startswith(('/System/Library/', '/usr/lib/')) and '..' not in PurePosixPath(ref).parts


def audit_links(contents, executable, dynamic_roots, runtime=None, *, upstream=None):
    contents = contents.resolve(strict=True)
    images = bundle_images(contents, upstream=upstream)
    executable = executable.resolve(strict=True)
    if executable not in images or images[executable].kind != 'execute':
        raise ValueError('main executable is not an arm64 macOS MH_EXECUTE image')
    newest = max(images, key=lambda path: images[path].minos)
    minimum = images[newest].minos
    if minimum > MACOS_TARGET:
        raise ValueError(f'{newest.relative_to(contents)}: macOS minos {version_string(minimum)} '
                         f'exceeds deployment target {version_string(MACOS_TARGET)}')
    # Only the hash-verified, unmodified upstream applications have independent dyld contexts.
    # Their install IDs are producer identities, not loads (Chromium also dlopens ./libvulkan).
    vendors = {}
    for app in (upstream or {}).values():
        for path, image in images.items():
            if path.is_relative_to(app):
                if image.kind == 'execute' and (not path.stat().st_mode & 0o111 or not os.access(path, os.X_OK)):
                    raise ValueError(f'{path.relative_to(contents)}: non-executable upstream helper')
                vendors[path] = app
    def member(path, loader, ref):
        if not path.is_relative_to(contents):
            raise ValueError(f'{loader.relative_to(contents)}: path escapes Contents: {ref}')
        if loader in vendors and not path.is_relative_to(vendors[loader]):
            raise ValueError(f'{loader.relative_to(contents)}: path escapes upstream application: {ref}')
        return path
    def runpaths(path, main, inherited):
        # The official, digest-pinned DSH helper carries Swift toolchain rpaths but loads
        # only absolute system libraries. Never use those search paths for resolution.
        if path in vendors and vendors[path] == upstream.get('computerUse'):
            if any(not _system(ref) for ref in images[path].loads):
                raise ValueError('unexpected non-system load in DSH Computer Use')
            return ()
        local = [member(_anchored(r, path, main), path, r) for r in images[path].rpaths]
        return tuple(dict.fromkeys([*local, *inherited]))
    def resolve(ref, loader, main, runs):
        if ref.startswith('@rpath/'):
            tail = ref[len('@rpath/'):]
            if not tail or tail.startswith('/'):
                raise ValueError(f'{loader.name}: invalid dependency {ref}')
            for rpath in runs:
                candidate = member((rpath / tail).resolve(), loader, ref)
                if candidate.exists():
                    return candidate
            raise ValueError(f'{loader.relative_to(contents)}: unresolved {ref}; searched {[str(p.relative_to(contents)) for p in runs]}')
        return member(_anchored(ref, loader, main), loader, ref)
    main_runs = runpaths(executable, executable, ())
    runtime_root = runtime[0].resolve(strict=True) if runtime else None
    runtime_main = runtime[1].resolve(strict=True) if runtime else None
    runtime_runs = runpaths(runtime_main, runtime_main, ()) if runtime else ()
    queue = deque([(executable, executable, ())]); seen = set(); reached = set(); edges = {}
    def schedule(path):
        real = path.resolve(strict=True)
        member(real, executable, str(path))
        if real not in images:
            raise ValueError(f'{path.relative_to(contents)}: expected an arm64 Mach-O runtime image')
        if images[real].kind == 'execute':
            queue.append((real, real, ()))
        else:
            main = runtime_main if runtime_root and real.is_relative_to(runtime_root) else executable
            queue.append((real, main, runtime_runs if main == runtime_main else main_runs))
    for root in dynamic_roots:
        if root.resolve(strict=True) not in images or images[root.resolve(strict=True)].kind not in ('dylib','bundle'):
            raise ValueError(f'{root.relative_to(contents)}: plugin is not an arm64 loadable module')
        schedule(root)
    for path, image in images.items():
        if path.is_relative_to(contents / 'PlugIns') or image.kind == 'execute':
            schedule(path)
    def drain():
        while queue:
            loader, main, inherited = queue.popleft()
            runs = runpaths(loader, main, inherited)
            key = (loader, main, runs)
            if key in seen:
                continue
            seen.add(key); reached.add(loader)
            image = images[loader]
            if image.install_id and loader not in vendors and resolve(image.install_id, loader, main, runs) != loader:
                raise ValueError(f'{loader.relative_to(contents)}: install ID does not identify this dylib: {image.install_id}')
            for ref in image.loads:
                if _system(ref):
                    target = ref
                else:
                    actual = resolve(ref, loader, main, runs)
                    if actual not in images or images[actual].kind != 'dylib':
                        raise ValueError(f'{loader.relative_to(contents)}: missing or invalid dylib for {ref}')
                    queue.append((actual, main, runs)); target = actual.relative_to(contents).as_posix()
                edge = (loader.relative_to(contents).as_posix(), ref)
                if edge in edges and edges[edge] != target:
                    raise ValueError(f'{edge[0]}: ambiguous load of {ref}')
                edges[edge] = target
    drain()
    # Even plugins/frameworks not selected in this run must not retain an SDK dependency.
    for path in images:
        if path not in reached:
            schedule(path); drain()
    return {'architecture': 'arm64', 'target': 'macOS', 'minimumSystemVersion': version_string(minimum), 'images': {
        path.relative_to(contents).as_posix(): {'slices': image.architectures, 'type': image.kind,
            'minos': version_string(image.minos),
            'id': image.install_id or None, 'rpaths': image.rpaths} for path, image in sorted(images.items())},
        'loads': [{'from': f, 'name': n, 'resolved': target} for (f, n), target in sorted(edges.items())]}
