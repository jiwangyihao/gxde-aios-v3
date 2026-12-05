#!/usr/bin/env python3
"""Run the native boot probe through an explicitly authorized Python runner CLI.

The Wine x64 runner must accept --release/--probe/--intent/--renderer/--out and
--timeout/--init-timeout and enforce its own permitted roots and private
network/display/profile namespaces. --evidence-root only bounds this adapter's
output; it is not a runner grant. The old fixed run-witness.sh entry does not
implement this protocol. Never import runner internals or change its allowlist.
Native Windows must use boot-probe.exe directly; these results are Wine x64.

Current receipts provide child declarations and a self-reported swap, not
observed effective child/host renderer environments, a capture-side QWindow
identity or a reliable presentation-to-image association. Those proof gaps
remain unconfirmed even when the signal, image hash and byte cutoff match.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

sys.dont_write_bytecode = True
from check_first_screen import check


def identity(path):
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': digest}


_FRAME_FIELDS = {'event', 'pid', 'hwnd', 'qwindow', 'graphicsApi'}
_GRAPHICS_APIS = {'Software', 'OpenGL', 'Direct3D11', 'Direct3D12', 'Vulkan', 'Metal'}
_LOG_PREFIX = re.compile(r'^\[gxde-witness pid=(\d+) category=([^ ]+) type=([^]]+)\]\s*(.*)$')
_GRAPHICS_FAILURE = re.compile(
    r'\b(?:failed|unable) to (?:create|initialize|init|build|resize|start|end|present|make)\b[^\r\n]*'
    r'(?:rhi|graphics|d3d|dxgi|opengl|vulkan|swapchain|frame|direct\s*composition|dcomposition)'
    r'|\b(?:graphics )?device lost\b|DXGI_ERROR_DEVICE_(?:REMOVED|RESET|HUNG)'
    r'|(?:direct\s*composition|dcomposition)[^\r\n]*(?:E_NOTIMPL|0x80004001|not implemented|failed)', re.I)


def _unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f'duplicate JSON field {key}')
        fields[key] = value
    return fields


def _read_receipt(path):
    return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=_unique_fields)


def _handle(value):
    return int(value, 16) if isinstance(value, str) and re.fullmatch(r'0x[0-9a-fA-F]{1,16}', value) else 0


def frame_evidence(directory, document):
    """Match the hook's PID/HWND; its QWindow/API remain self-reported signals."""
    selections, frames, rejected, failures = [], [], [], []
    log_bytes = {}
    executable = document.get('executable', {})
    window = document.get('window') or {}
    pid, hwnd = executable.get('pid'), _handle(window.get('hwnd'))
    if type(pid) is not int or pid <= 0 or type(window.get('pid')) is not int or window.get('pid') != pid or not hwnd:
        rejected.append('No captured target PID/HWND to bind the frame signal')
    patterns = ((r'Creating QRhi with backend (\w+)', 'creation-attempt'),
                (r'Using QRhi with backend (\w+)', 'selected'),
                (r'Loading backend (\w+)', 'selected'))
    for name in ('stdout.log', 'stderr.log'):
        path = directory / name
        if not path.is_file():
            continue
        offset = 0
        with path.open('rb') as stream:
            for number, raw in enumerate(stream, 1):
                start = offset
                offset += len(raw)
                text = raw.decode('utf-8', errors='replace').rstrip()
                prefix = _LOG_PREFIX.fullmatch(text)
                message = prefix[4] if prefix else text
                origin = {'file': name, 'line': number, 'text': text}
                for pattern, phase in patterns:
                    match = re.search(pattern, message)
                    if match:
                        selections.append({**origin, 'backend': match[1], 'phase': phase})
                        break
                if (not prefix or int(prefix[1]) == pid) and _GRAPHICS_FAILURE.search(message):
                    failures.append(origin)
                if not message.startswith('GXDE_PORTAL_FRAME '):
                    continue
                try:
                    if not raw.endswith(b'\n'):
                        raise ValueError('incomplete firstFrameSwapped log record')
                    frame = json.loads(message.removeprefix('GXDE_PORTAL_FRAME '), object_pairs_hook=_unique_fields)
                    if (not isinstance(frame, dict) or set(frame) != _FRAME_FIELDS
                            or frame['event'] != 'firstFrameSwapped' or type(frame['pid']) is not int
                            or frame['pid'] <= 0 or not _handle(frame['hwnd']) or not _handle(frame['qwindow'])
                            or not isinstance(frame['graphicsApi'], str) or frame['graphicsApi'] not in _GRAPHICS_APIS):
                        raise ValueError('invalid firstFrameSwapped fields or graphicsApi')
                    if prefix and (int(prefix[1]) != frame['pid'] or (prefix[2], prefix[3]) != ('default', 'info')):
                        raise ValueError('frame log prefix does not match the emitting PID/info category')
                    frames.append({**origin, 'byte_start': start, 'byte_end': offset, 'event': frame})
                    if frame['pid'] != pid:
                        rejected.append(f'{name}:{number}: frame PID does not match capture')
                    if _handle(frame['hwnd']) != hwnd:
                        rejected.append(f'{name}:{number}: frame HWND does not match capture')
                except (ValueError, TypeError) as error:
                    rejected.append(f'{name}:{number}: {error}')
        log_bytes[name] = offset
    if len(frames) != 1:
        rejected.append('Require exactly one valid firstFrameSwapped record')
    if failures:
        rejected.append('Corresponding graphics failure in the owned process diagnostics')
    return {'status': 'unconfirmed' if rejected else 'matched', 'frames': frames,
            'rejections': rejected, 'graphicsFailures': failures, 'selections': selections, 'logBytes': log_bytes}


def assess_probe(document, renderer):
    environment = document.get('environment')
    environment = environment if isinstance(environment, dict) else {}
    declared = environment.get('child')
    valid_declaration = (isinstance(declared, dict)
                         and all(isinstance(key, str) and isinstance(value, str) for key, value in declared.items())
                         and len({key.upper() for key in declared}) == len(declared))
    # Missing/ambiguous records are unknown, not an observed empty environment.
    # A valid block is still only a declaration, not effective child/host readback.
    child = {key.upper(): value for key, value in declared.items()} if valid_declaration else None
    overrides = None if child is None else {key: child[key] for key in ('QT_QUICK_BACKEND', 'QSG_RHI_BACKEND') if key in child}
    drivers = None if child is None else {key: child[key] for key in ('LIBGL_ALWAYS_SOFTWARE', 'MESA_LOADER_DRIVER_OVERRIDE',
        'GALLIUM_DRIVER', 'VK_ICD_FILENAMES', 'VK_DRIVER_FILES', 'QT_OPENGL') if key in child}
    expected = {'QT_QUICK_BACKEND': 'software'} if renderer == 'software' else {}
    executable = document.get('executable', {})
    window = document.get('window') or {}
    capture = document.get('capture', {})
    modules = document.get('module_validation', {})
    pid = executable.get('pid')
    owner_bound = (type(pid) is int and pid > 0 and executable.get('identity_bound') is True
                   and type(window.get('pid')) is int and window.get('pid') == pid and bool(_handle(window.get('hwnd'))))
    return {'rendererRequest': renderer, 'childOverrides': overrides, 'driverOverrides': drivers,
            'childEnvironmentDeclarationValid': valid_declaration,
            'rendererOverridesValid': (valid_declaration and renderer in ('default', 'software')
                                       and environment.get('renderer_request') == renderer and overrides == expected
                                       and (renderer != 'default' or not drivers)),
            'windowOwnerBound': owner_bound,
            'displayedClientCaptured': capture.get('saved') is True,
            'nonblankClientCaptured': (capture.get('saved') is True and capture.get('file') == 'window.bmp'
                                       and capture.get('background_captured_before_launch') is True
                                       and capture.get('pixels', {}).get('nonblank') is True),
            'modulesBound': modules.get('ok') is True and modules.get('complete') is True and modules.get('errors') == [],
            'probeExit': document.get('probe_exit_code')}


def capture_boundary(directory):
    """Read only the image-bound window cutoff from this run's owner receipt."""
    path = directory / 'runner.json'
    if not path.is_file():
        return None
    runner = _read_receipt(path)
    return runner.get('backend', {}).get('capture_boundaries', {}).get('window')


def frame_precedes_capture(result):
    """Check actual-image/log order only, not which presentation was captured."""
    evidence = result['backendConfirmation']
    boundary = result.get('captureBoundary')
    image_hash = result['screen'].get('imageSha256')
    image = result.get('artifacts', {}).get('window.bmp', {})
    if (evidence['status'] != 'matched' or not isinstance(boundary, dict)
            or not isinstance(image_hash, str) or not re.fullmatch(r'[0-9a-f]{64}', image_hash)
            or image.get('sha256') != image_hash or type(image.get('bytes')) is not int or image['bytes'] <= 0
            or boundary.get('sha256') != image_hash):
        return False
    frame = evidence['frames'][0]
    channel = Path(frame['file']).stem
    before = boundary.get(channel + '_bytes_before_png')
    after = boundary.get(channel + '_bytes_after_png')
    available = evidence['logBytes'].get(frame['file'])
    if type(before) is not int or type(available) is not int or not 0 <= before <= available:
        return False
    if after is not None and (type(after) is not int or not before <= after <= available):
        return False
    return frame['byte_end'] <= before


def frame_proof_report(result):
    """Separate consistency of supplied evidence from unsupported proof claims."""
    gaps = []
    if not result['childEnvironmentDeclarationValid']:
        gaps.append('child-environment-missing-or-invalid')
    if not result['rendererOverridesValid']:
        gaps.append('renderer-declaration-incompatible')
    confirmation = result['backendConfirmation']
    if confirmation['status'] != 'matched':
        gaps.append('frame-signal-unmatched')
    elif (confirmation['frames'][0]['event']['graphicsApi'] == 'Software') != (result['rendererRequest'] == 'software'):
        gaps.append('renderer-lane-mismatch')
    if not frame_precedes_capture(result):
        gaps.append('capture-log-order-unbound')
    if type(result['runnerExit']) is not int or result['runnerExit'] != 0 or type(result['probeExit']) is not int or result['probeExit'] != 0:
        gaps.append('runner-or-probe-failed')
    if not result['windowOwnerBound']:
        gaps.append('window-ownership-unbound')
    if not result['modulesBound']:
        gaps.append('stage-modules-unbound')
    pixels = result['screen'].get('clientPixels')
    if (not result['displayedClientCaptured'] or not result['nonblankClientCaptured']
            or result['screen']['status'] != 'passed' or not isinstance(pixels, list) or len(pixels) != 2
            or any(type(size) is not int or size <= 0 for size in pixels)):
        gaps.append('client-content-unconfirmed')
    # These are interface capabilities, not reasons to discard independently
    # observed pixels or interaction. Summary booleans cannot manufacture them.
    return {'status': 'unconfirmed', 'supportedEvidenceConsistent': not gaps,
            'evidenceGaps': gaps, 'unobservedProof': [
                'child-effective-environment-unobserved',
                'wine-host-effective-environment-unobserved',
                'capture-qwindow-identity-unobserved',
                'present-capture-association-unproven']}


def run(args):
    if sys.platform != 'linux':
        raise ValueError('This adapter is Wine x64 on Linux only; use boot-probe.exe directly on authorized Windows')
    root = args.evidence_root.resolve(strict=True)
    runner_path = args.runner.resolve(strict=True)
    release = args.release.resolve(strict=True)
    probe = args.probe.resolve(strict=True)
    out = args.out.absolute()
    if out.resolve() != out or out == root or not out.is_relative_to(root):
        raise ValueError('--out must be a canonical new path strictly below --evidence-root')
    if not release.is_dir() or not probe.is_file() or not runner_path.is_file():
        raise ValueError('Require an existing release directory, native probe and authorized runner file')
    for protected in (release, probe, runner_path.parent):
        if out.is_relative_to(protected) or protected.is_relative_to(out):
            raise ValueError('Output must not overlap the release, probe or read-only runner runtime')
    executable = release / 'gxde-aios-desktop.exe'
    if not executable.resolve(strict=True).is_relative_to(release):
        raise ValueError('The consumer executable must be inside the release')
    bindings = {'executable': identity(executable), 'probe': identity(probe), 'runner': identity(runner_path)}
    for name, relative in (('deployment', 'share/gxde-aios/windows-deployment.json'),
                           ('sdk', 'share/gxde-gxtk7-cross/layout.json')):
        path = release / relative
        if path.is_file():
            bindings[name] = identity(path)
    out.mkdir(parents=True, exist_ok=False)
    capture = out / 'capture'
    capture.mkdir()
    command = [sys.executable, '-B', str(runner_path), '--release', str(release), '--probe', str(probe),
               '--intent', args.intent, '--renderer', args.renderer, '--out', str(capture),
               '--timeout', str(args.timeout), '--init-timeout', str(args.init_timeout)]
    invocation = {'schema': 'gxde.windows.wine-probe.v1', 'execution': 'Wine x64 on Linux',
                  'nativeWindows': False, 'architecture': 'x64', 'intent': args.intent,
                  'argv': sys.argv, 'bindings': bindings, 'rendererRequest': args.renderer,
                  'runnerCommand': command, 'adapterOutputRoot': str(out),
                  'runnerAuthorizationRequired': True, 'adapterGrantsAuthorization': False}
    (out / 'invocation.json').write_text(json.dumps(invocation, indent=2) + '\n', encoding='utf-8')
    with (out / 'adapter.stdout.log').open('w') as stdout, (out / 'adapter.stderr.log').open('w') as stderr:
        # Do not import or call the runner's internal run(): its CLI owns the
        # authorization checks and its permitted session/output root policy.
        process = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                                 cwd=out, env={'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8',
                                               'LC_ALL': 'C.UTF-8', 'HOME': str(out), 'TMPDIR': str(out)})
        exit_code = process.returncode
    receipt = capture / 'receipt.json'
    document = _read_receipt(receipt) if receipt.is_file() else {}
    graphics = frame_evidence(capture, document)
    result = {**assess_probe(document, args.renderer), 'execution': invocation['execution'],
              'nativeWindows': False, 'architecture': 'x64', 'runnerExit': exit_code,
              'backendSelections': graphics.pop('selections'), 'backendConfirmation': graphics,
              'captureBoundary': capture_boundary(capture),
              'screen': {'status': 'not-captured'},
              'artifacts': {name: identity(capture / name) for name in
                            ('receipt.json', 'runner.json', 'stdout.log', 'stderr.log', 'window.bmp')
                            if (capture / name).is_file()}}
    if result['displayedClientCaptured']:
        try:
            result['screen'] = check(args.intent, capture / 'window.bmp')
        except (OSError, ValueError, ImportError, subprocess.TimeoutExpired) as error:
            result['screen'] = {'status': 'unavailable', 'reason': str(error)}
    result['schema'] = 'gxde.windows.frame-diagnostics.v1'
    result['frameAssessment'] = frame_proof_report(result)
    result['frameSignalMatched'] = graphics['status'] == 'matched'
    result['backendEvidenceScope'] = 'Declared child settings, native owner/module summaries, self-reported swap identity/API, image hashes and log order are independent diagnostics. Supported interfaces do not establish effective child/Wine-host environments, capture-side QWindow identity or reliable present-to-capture association; this report is not automatic acceptance.'
    (out / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'result': str(out / 'result.json'), 'runnerExit': exit_code,
                      'frameAssessment': result['frameAssessment'], 'nativeWindows': False}))
    return exit_code or 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('runner', 'evidence-root', 'release', 'probe', 'out'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--intent', choices=('chat', 'portal', 'todo'), required=True)
    parser.add_argument('--renderer', choices=('default', 'software'), default='default')
    parser.add_argument('--timeout', type=int, default=75)
    parser.add_argument('--init-timeout', type=int, default=20)
    args = parser.parse_args()
    if not 1 <= args.timeout <= 300 or not 1 <= args.init_timeout <= 60:
        parser.error('timeout must be 1..300; init-timeout must be 1..60')
    try:
        return run(args)
    except (OSError, ValueError, ImportError) as error:
        parser.exit(2, f'Wine probe: {error}\n')


if __name__ == '__main__':
    sys.exit(main())
