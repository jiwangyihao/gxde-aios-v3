#!/usr/bin/python3
"""Strict offline grid-first audit; the cross-first positive auditor is unchanged."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

import audit as a

BOUNDARY = 'org.gxde.F132.GridFirst'
CHOICES = ('F132 other choice', 'F132 source choice 2')
CHOOSER = 'org.gxde.F132.CrossChooser'
IMAGE_LIMIT = 64 * 1024 * 1024
# Take both background frames before asking for a software cursor. A compositor
# may retain the cursor in its last scanout until the output is damaged again.
CAPTURE_MODES = {'plain': False, 'plain-confirm': False, 'cursor': True, 'cursor-confirm': True}
MOTION_FRAMES = {'transit': True, 'transit-confirm': True, 'moved': True, 'moved-confirm': True}
INPUTS = {'/probe/source', '/probe/target', '/probe/pointer', '/probe/consumer',
          '/gx/usr/bin/gxde-wlcom', '/lab/usr/bin/labwc', '/lab/usr/bin/wlr-randr', '/lab/usr/bin/grim',
          '/usr/bin/python3', '/usr/bin/dbus-daemon', '/usr/bin/dbus-monitor', '/usr/bin/bwrap',
          '/probe/private-session.sh', '/probe/sandbox.py', '/probe/scenario.py', '/probe/audit.py',
          '/probe/grid_first.py', '/probe/grid_first_audit.py', '/etc/passwd', '/etc/group'}


def insist(condition, reason):
    if not condition: raise a.EvidenceError(reason)


def ppm(root, name, files=None):
    if files is not None:
        with files.opened(name, IMAGE_LIMIT) as (stream, capture):
            raw = stream.read(IMAGE_LIMIT + 1)
            capture.update(inspectedBytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
    else:
        fd = os.open(Path(root) / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            st = os.fstat(stream.fileno())
            insist(stat.S_ISREG(st.st_mode) and st.st_size <= IMAGE_LIMIT, 'not a bounded native capture')
            raw = stream.read(IMAGE_LIMIT + 1)
    # grim's PPM path is lossless P6 RGB. Reject other encodings rather than
    # converting an unknown image or accepting a metadata-only receipt.
    header = re.match(rb'P6\s+(\d+)\s+(\d+)\s+255\n', raw)
    insist(header is not None and len(raw) <= IMAGE_LIMIT, 'invalid native PPM capture: ' + name)
    width, height = map(int, header.groups())
    insist(0 < width <= 8192 and 0 < height <= 8192 and len(raw) - header.end() == width * height * 3,
           'incomplete native pixel raster: ' + name)
    return width, height, memoryview(raw)[header.end():], hashlib.sha256(raw).hexdigest()


def cursor_receipt(root, label, outputs, expected_output, point, files=None):
    insist(label in ('before', 'after') and expected_output in ('WL-1', 'WL-2'), 'invalid cursor observation label')
    insist(isinstance(point, list) and len(point) == 2 and all(type(v) is int for v in point), 'invalid observed point')
    result = {}; active = []
    for output in outputs:
        name = output['name']
        scale = int(output['scale'])
        insist(name in ('WL-1', 'WL-2') and name not in result and output['scale'] == scale and scale in (1, 2), 'ambiguous cursor output')
        images = [ppm(root, f'grid-{label}-{name}-{variant}.ppm', files) for variant in CAPTURE_MODES]
        width, height = images[0][:2]
        insist(all(image[:2] == (output['pixelWidth'], output['pixelHeight']) for image in images), 'capture differs from actual output mode')
        plain, plain_confirm, cursor, cursor_confirm = (image[2] for image in images)
        insist(plain == plain_confirm and cursor == cursor_confirm, 'native capture pair changed: ' + label + '/' + name)
        changed = 0; x1 = width; y1 = height; x2 = y2 = -1
        if plain != cursor:
            for y in range(height):
                start = y * width * 3; end = start + width * 3
                if plain[start:end] == cursor[start:end]: continue
                for x in range(width):
                    i = start + x * 3
                    if plain[i:i + 3] != cursor[i:i + 3]:
                        changed += 1; x1 = min(x1, x); y1 = min(y1, y); x2 = max(x2, x); y2 = max(y2, y)
                        insist(changed <= 16384 and x2 - x1 < 128 and y2 - y1 < 128, 'native cursor delta is not local and bounded')
        box = [x1, y1, x2 - x1 + 1, y2 - y1 + 1] if changed else None
        # Preserve the historical 1x receipt; mixed-scale rasters have no single global pixel space.
        result[name] = {'changedPixels': changed, **({'globalPixelBox': [x1 + output['x'], y1 + output['y'], *box[2:]] if box else None}
                        if scale == 1 else {'outputPixelBox': box}), 'bothPairsEqual': True,
                        'sha256': {variant: image[3] for variant, image in zip(CAPTURE_MODES, images)}}
        if changed:
            active.append(name)
            # The hotspot can border transparent cursor pixels. This is a
            # bounded tolerance around measured changed pixels, not a request
            # being relabelled as an observation.
            px, py = (scale * (point[i] - output[axis]) for i, axis in enumerate(('x', 'y')))
            insist(x1 - 16 * scale <= px <= x2 + 1 + 16 * scale and y1 - 16 * scale <= py <= y2 + 1 + 16 * scale
                   and a.contained(box, [0, 0, width, height]), 'actual cursor is not at the synchronized held position')
    insist(set(result) == {'WL-1', 'WL-2'} and active == [expected_output], 'native cursor did not appear exclusively on the expected output')
    return {'output': active[0], 'outputs': result, 'basis': 'two stable native frames without then with cursor'}


def motion_receipt(root, outputs, first, second, files=None):
    # Composited drag sprites may already be in the base framebuffer. Verify
    # their translation using identical capture flags, never their visibility
    # solely from the virtual pointer request or a changed thumbnail.
    insist(all(isinstance(p, list) and len(p) == 2 and all(type(v) is int for v in p) for p in (first, second)), 'bad verification poses')
    shift = [b - a for a, b in zip(first, second)]
    insist(max(map(abs, shift)) >= 128 and 0 in shift, 'motion control needs disjoint points on one axis')
    marks = [{}, {}]; summary = {}
    for out in outputs:
        name = out['name']
        frames = [ppm(root, f'grid-after-{name}-{variant}.ppm', files) for variant in MOTION_FRAMES]
        w, h = frames[0][:2]
        scale = int(out['scale'])
        insist(scale in (1, 2) and out['scale'] == scale and all(f[:2] == (out['pixelWidth'], out['pixelHeight']) for f in frames), 'wrong motion capture output')
        a0, a1, b0, b1 = (f[2] for f in frames)
        insist(a0 == a1 and b0 == b1, 'native pose was not stationary on ' + name)
        summary[name] = {v: f[3] for v, f in zip(MOTION_FRAMES, frames)}
        if name == 'WL-1':
            insist(a0 == b0, 'source screen changed during neutral destination control'); continue
        insist(name == 'WL-2' and all(a.contains(a.rectangle(out), p) for p in (first, second)), 'neutral control left destination')
        poses = [(int((px - out['x']) * scale), int((py - out['y']) * scale)) for px, py in (first, second)]
        for y in range(h):
            start = y * w * 3
            if a0[start:start + w * 3] == b0[start:start + w * 3]: continue
            for x in range(w):
                i = start + x * 3
                if a0[i:i + 3] == b0[i:i + 3]: continue
                for side, (px, py) in enumerate(poses):
                    if max(abs(x - px), abs(y - py)) <= 48 * scale:
                        # Actual source pixel at the first position, actual
                        # destination pixel at the second, before any release.
                        marks[side][x - px, y - py] = bytes((a0 if side == 0 else b0)[i:i + 3]); break
                else: raise a.EvidenceError('movement changed pixels outside the two neutral cursor regions')
    common = marks[0].keys() & marks[1].keys()
    matches = sum(marks[0][k] == marks[1][k] for k in common)
    insist(set(summary) == {'WL-1', 'WL-2'} and len(common) >= 12 and 10 * len(common) >= 9 * max(map(len, marks))
           and matches >= max(8, len(common) // 2), 'no matching translated native seat marker')
    boxes = []
    dst = next(out for out in outputs if out['name'] == 'WL-2'); scale = int(dst['scale'])
    for mask, (px, py) in zip(marks, (first, second)):
        xs, ys = zip(*mask)
        boxes.append([px + min(xs)/scale, py + min(ys)/scale, (max(xs)-min(xs)+1)/scale, (max(ys)-min(ys)+1)/scale])
    return {'output': 'WL-2', 'measuredBoxes': boxes, 'commandDisplacement': shift,
            'pixelsPerPose': list(map(len, marks)), 'overlappingOffsets': len(common), 'equalTranslatedColors': matches,
            'stablePairsSha256': summary, 'basis': 'same held seat marker moves between two neutral points; source output unchanged'}


class GridTrace(a.WireTrace):
    def __init__(self, *args):
        super().__init__(*args)
        self.roundtrips = []; self.pending = {}; self.line_ends = {0}

    def consume(self, line, offset, raw):
        super().consume(line, offset, raw)
        self.line_ends.add(offset + len(raw))
        if self.role not in ('pointer', 'target'): return
        match = a.WIRE.fullmatch(raw.decode('utf-8').rstrip('\r\n'))
        if not match: return
        interface, method = match['interface'], match['method']
        try:
            if interface == 'wl_display' and method == 'sync' and match['arrow'] == '->':
                args = a.arguments(match['args']); insist(len(args) == 1, 'malformed display sync')
                ident = a.new_id(args[0], 'wl_callback')
                insist(ident not in self.pending, 'sync callback reused while live')
                self.pending[ident] = {'line': line, 'byteEnd': offset + len(raw), 'callback': ident, 'raw': raw.decode().strip()}
            elif interface == 'wl_callback' and method == 'done':
                ident = int(match['id']); request = self.pending.pop(ident, None)
                if request is None and self.role == 'target': return  # Not every surface callback is a display sync.
                insist(request is not None and match['arrow'] != '->', 'unattributed display callback')
                self.roundtrips.append({'request': request, 'doneLine': line, 'byteEnd': offset + len(raw), 'raw': raw.decode().strip()})
        except ValueError as error:
            self.error(str(error), {'role': self.role, 'line': line, 'byteOffset': offset, 'raw': raw.decode().strip()})


def raw_receipts(files, scenario, report):
    stages = a.mapping(scenario.get('stages')); participants = a.mapping(scenario.get('participants'))
    for role in a.ROLES:
        actual = []
        try:
            for _, _, raw in files.lines(role + '.stdout'):
                row = json.loads(raw, object_pairs_hook=a.json_object, parse_constant=a.bad_constant)
                insist(isinstance(row, dict), 'non-object client receipt')
                actual.append(row)
            report.require(a.mapping(participants.get(role)).get('ready') in actual, role + ': missing original ready stdout')
            for name, stage in stages.items():
                report.require(a.mapping(stage).get(role) in actual, name + ': no matching original ' + role + ' stdout receipt')
            with files.opened(role + '.rc', 32) as (stream, capture):
                raw = stream.read(33); capture['inspectedBytes'] = len(raw)
                report.require(raw == b'0\n' and a.mapping(scenario.get('exits')).get(role) == 0, role + ': original nonzero exit')
        except (OSError, ValueError, UnicodeError) as error:
            report.require(False, role + ': incomplete raw receipts: ' + str(error))
    with files.opened('scenario.rc', 32) as (stream, capture):
        raw = stream.read(33); capture['inspectedBytes'] = len(raw)
        report.require(raw == b'0\n', 'Original scenario exit was not zero', raw.decode('ascii', 'replace'))


def states_and_geometry(scenario, ready, report):
    stages = a.mapping(scenario.get('stages')); before = a.mapping(stages.get('beforePress'))
    outcome = scenario.get('outcome'); delivered = outcome == 'delivered'; refused = outcome == 'refused'
    mode = scenario.get('mode')
    report.require(mode in ('grid-first', 'grid-first-mixed') and ready.get('mode') == mode and outcome in ('delivered', 'not-offered', 'closed', 'refused') and
                   scenario.get('delivery') is delivered, 'Invalid grid-first outcome or mode')
    required = {'beforePress', 'sourceHeld', 'admission', 'released'}
    if not refused:
        required |= {'gridBefore', 'beforeCross', 'beforeCapture', 'beforeCaptureEnd', 'afterCross',
                     'afterSettledStart', 'afterSettled', 'afterCapture', 'afterCaptureEnd'}
    required |= {'gridSelected'} if delivered else {'beforeCancel', 'beforeRelease'}
    report.require(set(stages) == required, 'Missing or unexpected original grid-first stage set', sorted(stages))
    outputs = {r.get('name'): r for r in ready.get('outputs', []) if isinstance(r, dict)}
    src_rect, dst_rect = (a.rectangle(outputs.get(name)) for name in ('WL-1', 'WL-2'))
    report.require(len(ready.get('outputs', [])) == 2 and set(outputs) == {'WL-1', 'WL-2'} and src_rect and dst_rect and
                   src_rect[0] == src_rect[1] == dst_rect[1] == 0 and dst_rect[0] == src_rect[2] and
                   outputs['WL-1'].get('scale') == 1 and outputs['WL-2'].get('scale') == (2 if mode == 'grid-first-mixed' else 1) and
                   all(r.get('enabled') is True and r.get('transform') == 'normal' and r['width'] * r['scale'] == r.get('pixelWidth')
                       and r['height'] * r['scale'] == r.get('pixelHeight') for r in outputs.values()), 'Invalid native dual-output geometry')
    report.require(scenario.get('outputs') == ready.get('outputs') and scenario.get('beginRect') == [8, 8, 120, 56], 'Admission rectangle is not the original WL-1 rectangle')
    report.require(scenario.get('initialNative') == {'windows': [], 'layout': []}, 'Native session did not start empty')
    windows = a.layout_rows(before.get('windows'), report, 'beforePress.windows'); owned = {r['uuid']: r for r in windows}
    source = owned.get(scenario.get('sourceUuid'), {}); target = owned.get(scenario.get('targetUuid'), {})
    choices = scenario.get('choiceUuids', [])
    report.require(isinstance(choices, list) and len(choices) == 2 and len(set(choices)) == 2 and len(windows) == 4 and
                   set(owned) == {scenario.get('sourceUuid'), scenario.get('targetUuid'), *choices}, 'Missing owned ordinary source-side chooser windows')
    report.require((source.get('title'), source.get('appId')) == a.PEERS['source'][:2] and
                   (target.get('title'), target.get('appId')) == a.PEERS['target'][:2] and
                   a.contained(a.rectangle(source), src_rect) and a.contained(a.rectangle(target), dst_rect), 'Source/target identity or output changed')
    for ident, title in zip(choices, CHOICES):
        row = owned.get(ident, {})
        report.require((row.get('title'), row.get('appId')) == (title, CHOOSER) and a.contained(a.rectangle(row), src_rect), 'Chooser is not an owned ordinary WL-1 window')
    inputs = a.mapping(scenario.get('inputs')); original = a.decode_bytes(inputs.get('bytes64'))
    report.require(original and inputs.get('mime') == a.MIME and inputs.get('bytes') == len(original) and
                   inputs.get('sha256') == hashlib.sha256(original).hexdigest(), 'Original payload provenance is inconsistent')
    participants = a.mapping(scenario.get('participants')); pids = {r: a.mapping(before.get(r)).get('pid') for r in a.ROLES}
    report.require(all(a.integer(pid, 2) for pid in pids.values()) and len(set(pids.values())) == 4 and ready.get('compositorPid') not in pids.values(), 'Non-unique native participant PIDs')
    for role in a.ROLES:
        p = a.mapping(participants.get(role)); initial = a.mapping(p.get('ready'))
        report.require(p.get('pid') == pids[role] and p.get('exe') == '/probe/' + role and initial.get('e') == 'ready' and
                       initial.get('pid') == pids[role], role + ': unbound native participant')
    for name, row in stages.items():
        src, dst, ptr, cons = (a.mapping(row.get(role)) for role in a.ROLES)
        for role, state in zip(a.ROLES, (src, dst, ptr, cons)):
            report.require(state.get('pid') == pids[role] and (state.get('op') == 'S' if role == 'pointer' else state.get('e') == 'state'), name + ': nonsynchronous or foreign state')
        idle, final = name == 'beforePress', name == 'released'
        report.require(src.get('presses') == src.get('starts') == int(not idle) and a.integer(src.get('finishes')) and src['finishes'] <= 1 and
                       src.get('error') is None and src.get('originalMime') == a.MIME and src.get('originalBytes64') == inputs.get('bytes64') and
                       src.get('originalSha256') == inputs.get('sha256') and src.get('originalLength') == len(original), name + ': source gesture or original bytes changed')
        report.require(ptr.get('held') is (not idle and not final), name + ': original held pointer state changed')
        for role, state in (('source', src), ('target', dst)):
            report.require((state.get('title'), state.get('appId'), state.get('requestedOutput'), state.get('qpa')) == a.PEERS[role] and
                           state.get('compositorPid') == ready.get('compositorPid'), name + ': native surface identity changed')
        report.require(dst.get('error') is None and all(a.integer(dst.get(k)) for k in ('enters', 'drops', 'reads', 'accepts')), name + ': invalid target state')
        if not delivered or not final:
            report.require(all(dst.get(k) == 0 for k in ('drops', 'reads', 'accepts')) and dst.get('bytes64') is None and
                           dst.get('receivedMime') is None and dst.get('eof') is False, name + ': unauthorized or premature actual data')
        if name != 'gridSelected' and not final:
            report.require(dst.get('enters') == 0, name + ': target entered before inspected native tile selection')
        if not delivered:
            notices = int(outcome == 'not-offered' and name in ('beforeRelease', 'released'))
            report.require(dst.get('enters') == 0 and cons.get('drops') == notices and cons.get('accepted') is False
                           and cons.get('droppedUuid') == '', name + ': unexpected destination or transfer on cancellation')
        report.require(cons.get('owner') == scenario.get('owner') and cons.get('caller') == scenario.get('caller') and
                       cons.get('starts') == int(not idle) and cons.get('contractVersion') == 1 and
                       all(isinstance(cons.get(k), str) and re.fullmatch(r'\d+\.\d+\.\d+.*', cons[k]) for k in ('qtRuntime', 'qtBuild')), name + ': consumer identity/version changed')
        admitted = name not in ('beforePress', 'sourceHeld')
        report.require(cons.get('beginCount') == int(admitted) and cons.get('called') is admitted and
                       cons.get('granted') is (admitted and not refused), name + ': repeated/absent original admission')
        if admitted:
            report.require(cons.get('beginRect') == scenario.get('beginRect') and cons.get('code') == (2 if refused else 0), name + ': admission result/rectangle changed')
        if name in ('sourceHeld', 'gridBefore', 'beforeCross', 'beforeCapture', 'beforeCaptureEnd', 'gridSelected'):
            report.require(src.get('finishes') == 0 and src.get('dragging') is True and cons.get('ends') == cons.get('drops') == cons.get('closes') == 0,
                           name + ': original gesture/grant was not live')
        layout = a.layout_rows(row.get('layout'), report, name + '.layout')
        report.require(row.get('windows') == windows, name + ': ordinary window identities/geometry changed')
        report.require(all(tile['uuid'] in owned and tile['title'] == owned[tile['uuid']]['title'] and
                           tile['appId'] in ('', owned[tile['uuid']]['appId']) for tile in layout), name + ': unowned layout row')
        if idle or name in ('sourceHeld', 'beforeRelease', 'released') or refused:
            report.require(not layout, name + ': unexpected native layout')
        if final:
            report.require(src.get('finishes') == 1 and src.get('dragging') is False and cons.get('ends') == 1 and
                           src.get('action') in (('copy', 'ignore') if delivered else ('ignore',)), 'Missing actual source/consumer terminal')
    positions = a.mapping(scenario.get('positions'))
    report.require(a.contains(a.rectangle(source), positions.get('press')) and a.contains(src_rect, positions.get('drag')), 'Original drag did not begin on WL-1')
    if not refused:
        before_grid = a.mapping(stages.get('gridBefore')); before_cross = a.mapping(stages.get('beforeCross'))
        pre = a.layout_rows(before_cross.get('layout'), report, 'source-grid')
        report.fact('grantedStableSourceGrid', bool(pre) and set(choices) <= {r['uuid'] for r in pre} and
                    all(a.contained(a.rectangle(r), src_rect) for r in pre) and before_grid.get('layout') == pre and
                    before_cross.get('ns', 0) - before_grid.get('ns', 0) >= 400000000 and
                    all(a.mapping(stages.get(n)).get('layout') == pre for n in ('beforeCapture', 'beforeCaptureEnd')),
                    'No stable, nonempty actual source-output grid before crossing')
        settled = a.mapping(stages.get('afterSettled')); start = a.mapping(stages.get('afterSettledStart'))
        post = a.layout_rows(settled.get('layout'), report, 'after-cross-grid')
        report.require(start.get('layout') == post and settled.get('ns', 0) - start.get('ns', 0) >= 400000000 and
                       all(a.mapping(stages.get(n)).get('layout') == post for n in ('afterCapture', 'afterCaptureEnd')), 'After-cross layout was not observed settled')
        transit = positions.get('transit')
        report.require(a.contains(dst_rect, transit) and not any(a.contains(a.rectangle(r), transit) for r in windows), 'Crossing visited an ordinary window')
        control = positions.get('motionControl')
        report.require(a.contains(dst_rect, control) and not any(a.contains(a.rectangle(r), p) for r in [*windows, *post] for p in (transit, control)),
                       'Motion control visited an ordinary window or an offered tile')
        migration = 'did-migrate' if any(a.contained(a.rectangle(r), dst_rect) for r in post) else 'closed' if not post else 'source-output-only'
        report.require(scenario.get('migration') == migration, 'Claimed migration disagrees with actual layout')
        target_tiles = [r for r in post if r['uuid'] == scenario.get('targetUuid') and a.contained(a.rectangle(r), dst_rect)]
        report.require(scenario.get('targetOffered') is bool(target_tiles), 'Target-offered claim differs from actual WL-2 tile')
        if delivered:
            tile = a.only(target_tiles); point = positions.get('selection')
            report.require(bool(tile) and a.contains(a.rectangle(tile), point) and a.contains(dst_rect, point) and
                           not a.contains(a.rectangle(target), point) and not a.contains(scenario.get('beginRect'), point) and
                           not any(a.contains(a.rectangle(r), point) for r in post if r['uuid'] != scenario.get('targetUuid')) and
                           a.mapping(stages.get('gridSelected')).get('layout') == post and scenario.get('layout') == post,
                           'Delivery was not selected through an actual WL-2 tile outside its ordinary target')
        elif outcome == 'closed':
            report.require(not post and a.mapping(settled.get('consumer')).get('closes') == 1, 'Closed outcome lacks actual closure')
        else:
            cons = a.mapping(settled.get('consumer')); src = a.mapping(settled.get('source'))
            report.require(outcome == 'not-offered' and bool(post) and not target_tiles and cons.get('ends') == cons.get('closes') == 0 and
                           cons.get('granted') is True and src.get('dragging') is True and src.get('finishes') == 0,
                           'Not-offered is not a bounded live-grant negative')
    else:
        report.require(scenario.get('migration') == 'not-tested' and scenario.get('captures') == {} and
                       a.mapping(scenario.get('admission')).get('reason') == 'The compositor refused BeginPortal', 'Refusal was relabelled as a migration observation')
    if not delivered:
        neutral = positions.get('neutralRelease'); end = a.mapping(stages.get('beforeRelease')); cons = a.mapping(end.get('consumer'))
        report.require(a.contains(dst_rect, neutral) and not any(a.contains(a.rectangle(r), neutral) for r in windows) and
                       cons.get('hideCount') == 1 and cons.get('mapped') is False and end.get('layout') == [] and
                       a.mapping(end.get('pointer')).get('held') is True, 'Negative did not cancel before one neutral release')
    else:
        dst = a.mapping(a.mapping(stages.get('released')).get('target')); cons = a.mapping(a.mapping(stages.get('released')).get('consumer'))
        received = a.decode_bytes(dst.get('bytes64'))
        report.fact('actualOriginalBytesEOF', received == original and dst.get('length') == len(original) and dst.get('sha256') == inputs.get('sha256') and
                    dst.get('receivedMime') == a.MIME and dst.get('eof') is True and all(dst.get(k) == 1 for k in ('drops', 'accepts', 'reads')) and
                    cons.get('drops') == 1 and cons.get('accepted') is True and cons.get('droppedUuid') == scenario.get('targetUuid') and
                    a.integer(dst.get('pipeDevice')) and a.integer(dst.get('pipeInode'), 1) and a.integer(dst.get('readFd')) and
                    a.integer(dst.get('receiveFd')) and dst.get('readFd') != dst.get('receiveFd'), 'Partial transfer is not original-byte delivery')
    report.result['geometry'] = {'outputs': outputs, 'windows': windows, 'positions': positions}
    report.result['stages'] = stages
    return windows


def wire_checks(traces, scenario, report):
    source, target, pointer = (traces[r] for r in ('source', 'target', 'pointer'))
    stages = a.mapping(scenario.get('stages')); delivered = scenario.get('outcome') == 'delivered'
    if delivered:
        # Reuse every strict original transfer assertion, never weaken one to
        # make a negative or a partial positive pass.
        a.wire_facts(traces, scenario, report)
    starts = source.selected('wl_data_device', 'start_drag'); start = a.only(starts)
    presses = [r for r in source.selected('wl_pointer', 'button') if r.get('state') == 1]; press = a.only(presses)
    report.fact('oneOriginalPressStart', len(starts) == len(presses) == 1 and start.get('dataSource') and
                start.get('section') == press.get('section') == 'held' and press.get('button') == 272 and
                press.get('serial', 0) > 0 and press.get('serial') == start.get('serial') and
                press.get('seatId') == start.get('seatId') and press.get('focus') == start.get('origin') and press.get('line', 0) < start.get('line', 0),
                'Not one original native source press/serial/seat/start')
    for name, stage in stages.items():
        if name != 'beforePress':
            state = a.mapping(stage.get('source'))
            report.require(state.get('pressSerial') == press.get('serial') and state.get('startSerial') == start.get('serial'), name + ': native serial changed')
        for role in ('source', 'target', 'pointer'):
            mark = a.mapping(stage.get('wireMarks')).get(role)
            trace = traces[role]
            report.require(a.integer(mark, 1) and mark in trace.line_ends, name + ': missing complete-line original wire boundary')
    for role, trace in (('source', source), ('target', target)):
        report.require(not any(r['section'] != 'setup' for r in trace.forbidden), role + ': explicit activation/placement after press')
        report.require(not trace.selected('wl_data_device', 'set_selection'), role + ': clipboard substituted for original drag')
        surface_id = start.get('origin') if role == 'source' else a.mapping(a.mapping(stages.get('beforePress')).get('target')).get('surfaceId')
        surface = a.only([r for r in trace.press_surfaces if r['surface']['id'] == surface_id])
        top = a.only(surface.get('toplevels', [])); out = a.only(surface.get('outputs', []))
        report.require((top.get('title'), top.get('appId')) == a.PEERS[role][:2] and out.get('name') == a.PEERS[role][2], role + ': actual xdg surface/output is not attributable')
    held_source = a.mapping(a.mapping(stages.get('sourceHeld')).get('wireMarks')).get('source', 0)
    report.require(start.get('byteEnd', 1) <= held_source, 'Native start was not observed before source-side admission')
    pre = a.mapping(stages.get('sourceHeld')).get('wireMarks', {}).get('target', 0)
    post = a.mapping(stages.get('admission')).get('wireMarks', {}).get('target', 0)
    fence = [r for r in target.roundtrips if pre < r['request']['byteEnd'] < r['byteEnd'] <= post]
    report.fact('liveReceiverBeforeAdmission', len(fence) == 1 and not target.pending,
                'No unique, acknowledged native receiver fence in the held interval')
    source_buttons = source.selected('wl_pointer', 'button')
    report.require(all(r.get('button') == 272 and r.get('state') in (0, 1) for r in source_buttons) and
                   sum(r.get('state') == 0 for r in source_buttons) <= 1 and
                   all(r.get('section') == 'release' for r in source_buttons if r.get('state') == 0), 'Additional source button or early release')
    offered = source.selected('wl_data_source', 'offer')
    report.require(any(r.get('object') == start.get('dataSource') and r.get('mime') == a.MIME and r['line'] < start.get('line', 0) for r in offered), 'Original native MIME never offered')
    if not delivered:
        report.fact('noUnauthorizedNativeData', not source.selected('wl_data_source', 'send') and
                    not target.selected('wl_data_device', 'enter') and not target.selected('wl_data_device', 'drop') and
                    not target.selected('wl_data_offer', 'accept') and not target.selected('wl_data_offer', 'receive') and
                    not target.selected('wl_data_offer', 'finish'), 'Negative has a native target offer/accept/drop/read or source data send')
        # Per wl_data_source, dnd_drop_performed means physical release, not acceptance.
        performed = source.selected('wl_data_source', 'dnd_drop_performed')
        report.require(not source.selected('wl_data_source', 'dnd_finished'), 'A destination finished a cancelled transfer')
        cancelled = source.selected('wl_data_source', 'cancelled')
        earliest = a.mapping(stages.get('beforeCross' if scenario.get('outcome') == 'closed' else 'beforeCancel')).get('wireMarks', {}).get('source', 0)
        report.require(len(cancelled) == 1 and cancelled[0].get('object') == start.get('dataSource') and
                       cancelled[0]['byteOffset'] >= earliest, 'No attributable original native cancellation after the observed boundary')
        report.require(len(performed) <= 1 and all(r.get('direction') == 'event' and r.get('section') == 'release' and
                       r.get('object') == start.get('dataSource') and r['line'] < a.only(cancelled).get('line', 0) for r in performed),
                       'Physical-release notice is not attributable to the subsequently cancelled source')
        report.result['sourcePhysicalReleaseNotices'] = [a.anchor(r) for r in performed]
    buttons = pointer.selected('zwlr_virtual_pointer_v1', 'button'); moves = pointer.selected('zwlr_virtual_pointer_v1', 'motion_absolute')
    frames = pointer.selected('zwlr_virtual_pointer_v1', 'frame')
    report.require([(r.get('button'), r.get('state'), r.get('section')) for r in buttons] == [(272, 1, 'held'), (272, 0, 'release')], 'Not exactly one native button-down/up')
    report.require(not pointer.selected('zwlr_virtual_pointer_v1', 'motion') and not pointer.forbidden and
                   not any(r['interface'] == 'zwlr_virtual_pointer_v1' and r['method'].startswith('axis') for r in pointer.events), 'Unaccounted pointer input')
    actions = sorted(moves + buttons, key=lambda r: r['line'])
    for i, action in enumerate(actions):
        stop = actions[i + 1]['line'] if i + 1 < len(actions) else 10**12
        report.require(any(action['line'] < f['line'] < rt['request']['line'] < rt['doneLine'] < stop
                           for f in frames for rt in pointer.roundtrips), 'Native input lacks an acknowledged frame/sync boundary', a.anchor(action))
    positions = a.mapping(scenario.get('positions')); outputs = scenario.get('outputs', [])
    extent = [max(r['x'] + r['width'] for r in outputs), max(r['height'] for r in outputs)]
    def at(move, point):
        return [move.get('xExtent'), move.get('yExtent')] == extent and [move.get('x'), move.get('y')] == point
    if len(buttons) == 2:
        held_moves = [m for m in moves if buttons[0]['line'] < m['line'] < buttons[1]['line']]
        labels = (['drag'] + ([] if scenario.get('outcome') == 'refused' else ['transit', 'motionControl']) +
                  ['selection' if delivered else 'neutralRelease'])
        report.require(len(held_moves) == len(labels) and all(at(move, positions.get(label)) for move, label in zip(held_moves, labels)),
                       'Native held path contains an unaccounted motion or crosses before admission')
        for label, button in zip(('press', 'selection' if delivered else 'neutralRelease'), buttons):
            preceding = [m for m in moves if m['line'] < button['line']]
            report.require(bool(preceding) and at(preceding[-1], positions.get(label)), 'Native final motion does not match ' + label)
        if scenario.get('outcome') != 'refused':
            pre = a.mapping(stages.get('beforeCaptureEnd')).get('wireMarks', {}).get('pointer', 0)
            post = a.mapping(stages.get('afterCross')).get('wireMarks', {}).get('pointer', 0)
            crossing = [m for m in moves if pre <= m['byteOffset'] < post]
            report.fact('oneSynchronizedHeldCrossing', len(crossing) == 1 and at(crossing[0], positions.get('transit')) and
                        buttons[0]['line'] < crossing[0]['line'] < buttons[1]['line'] and
                        any(crossing[0]['line'] < rt['request']['line'] < rt['doneLine'] and rt['byteEnd'] <= post for rt in pointer.roundtrips),
                        'No acknowledged crossing between the actual before/after observations')
            begin = a.mapping(stages.get('afterCapture')).get('wireMarks', {}).get('pointer', 0)
            end = a.mapping(stages.get('afterCaptureEnd')).get('wireMarks', {}).get('pointer', 0)
            control = [m for m in moves if begin <= m['byteOffset'] < end]
            report.require(len(control) == 1 and at(control[0], positions.get('motionControl')) and
                           any(control[0]['line'] < rt['request']['line'] < rt['doneLine'] and rt['byteEnd'] <= end for rt in pointer.roundtrips),
                           'No single synchronized destination motion during the pixel witness')
    report.require(all(trace.messages and not trace.problems and trace.press_seen and trace.mark_seen for trace in traces.values()), 'Partial or malformed native wire trace')
    report.result['pointerRoundtrips'] = pointer.roundtrips
    report.require(not pointer.pending, 'Pointer trace ends with an unacknowledged synchronization')


def capture_checks(files, scenario, report):
    captures = a.mapping(scenario.get('captures'))
    if scenario.get('outcome') == 'refused': return
    report.require(set(captures) == {'before', 'after'}, 'Missing two-sided native seat captures')
    for label, output, key in (('before', 'WL-1', 'drag'), ('after', 'WL-2', 'transit')):
        row = a.mapping(captures.get(label)); frames = a.mapping(row.get('frames')); positions = a.mapping(scenario.get('positions'))
        modes = CAPTURE_MODES if label == 'before' else MOTION_FRAMES
        actual = (cursor_receipt(files.root, label, scenario['outputs'], output, positions.get(key), files) if label == 'before' else
                  motion_receipt(files.root, scenario['outputs'], positions.get(key), positions.get('motionControl'), files))
        report.fact(label + 'ActualNativeCursor', row.get('cursor') == actual and row.get('output') == output and row.get('point') == positions.get(key), 'Recorded cursor evidence disagrees with original native rasters')
        expected = {f'grid-{label}-{name}-{variant}' for name in ('WL-1', 'WL-2') for variant in modes}
        report.require(set(frames) == expected, 'Missing cursor-inclusion/cursor-free capture child')
        for name in ('WL-1', 'WL-2'):
            for variant, include_cursor in modes.items():
                stem = f'grid-{label}-{name}-{variant}'; child = a.mapping(frames.get(stem))
                scale_args = ['-s', str(int(next(o['scale'] for o in scenario['outputs'] if o['name'] == name)))] if scenario['mode'] == 'grid-first-mixed' else []
                argv = ['/lab/usr/bin/grim', '-t', 'ppm', '-o', name] + scale_args + (['-c'] if include_cursor else []) + ['/evidence/' + stem + '.ppm']
                report.require(child.get('argv') == argv and child.get('exe') == '/lab/usr/bin/grim' and a.integer(child.get('pid'), 2) and
                               child.get('exit') == 0 and child.get('timedOut') is False, 'Capture child failed or used different arguments')
                outputs = {}; xdg = {}; requests = []; ready = 0
                for _, _, raw in files.lines(stem + '.wire'):
                    text = raw.decode().rstrip('\r\n'); match = a.WIRE.fullmatch(text)
                    if not match:
                        report.require(not a.WIRE_HINT.search(text), 'Malformed native capture wire line'); continue
                    interface, method = match['interface'], match['method']; args = a.arguments(match['args']); ident = int(match['id'])
                    if interface == 'wl_output' and method == 'name': outputs[ident] = a.wire_string(args[0])
                    elif interface == 'zxdg_output_manager_v1' and method == 'get_xdg_output': xdg[a.new_id(args[0], 'zxdg_output_v1')] = a.reference(args[1], 'wl_output')
                    elif interface == 'zxdg_output_v1' and method == 'name': outputs[xdg.get(ident)] = a.wire_string(args[0])
                    elif interface == 'zwlr_screencopy_manager_v1' and method == 'capture_output':
                        report.require(match['arrow'] == '->' and len(args) == 3, 'Not a native whole-output screencopy request')
                        if len(args) == 3: requests.append((a.uint(args[1]), a.reference(args[2], 'wl_output')))
                    elif interface == 'zwlr_screencopy_frame_v1' and method == 'ready': ready += 1
                    report.require(not (interface == 'wl_display' and method == 'error') and not (interface == 'zwlr_screencopy_frame_v1' and method == 'failed'), 'Native screencopy failed')
                report.require(len(requests) == ready == 1 and requests[0][0] == int(include_cursor) and outputs.get(requests[0][1]) == name,
                               'Image has no matching native output/cursor-inclusion request and ready event')
    report.result['actualCursorCaptures'] = captures


def consumer_wire(files, scenario, report):
    mark = a.mapping(a.mapping(a.mapping(scenario.get('stages')).get('beforePress')).get('wireMarks')).get('consumer', 0)
    surfaces = {}; xdg = {}; titles = {}; setup = []; found = False
    for line, offset, raw in files.lines('consumer.wire'):
        found |= offset + len(raw) == mark
        text = raw.decode().rstrip('\r\n'); match = a.WIRE.fullmatch(text)
        if not match:
            report.require(not a.WIRE_HINT.search(text), 'Malformed consumer native wire'); continue
        pair = (match['interface'], match['method'])
        report.require(pair != ('wl_display', 'error'), 'Consumer native protocol error')
        if match['arrow'] != '->': continue
        args = a.arguments(match['args']); ident = int(match['id'])
        if pair == ('xdg_wm_base', 'get_xdg_surface'): surfaces[a.new_id(args[0], 'xdg_surface')] = a.reference(args[1], 'wl_surface')
        elif pair == ('xdg_surface', 'get_toplevel'): xdg[a.new_id(args[0], 'xdg_toplevel')] = surfaces.get(ident)
        elif pair == ('xdg_toplevel', 'set_title'): titles[xdg.get(ident)] = a.wire_string(args[0])
        if pair == ('xdg_activation_v1', 'activate') and offset + len(raw) <= mark:
            title = titles.get(a.reference(args[1], 'wl_surface'))
            report.require(title in CHOICES, 'Setup activation was not for an owned chooser'); setup.append({'line':line,'title':title}); continue
        if pair == ('xdg_activation_v1', 'get_activation_token'):
            report.require(offset + len(raw) <= mark, 'Consumer requested activation during the gesture')
        report.require(pair not in a.FOCUS_REQUESTS and pair not in {('wl_data_offer', 'receive'), ('wl_data_offer', 'finish'),
                       ('wl_data_device', 'start_drag'), ('wl_data_device', 'set_selection')}, 'Consumer activated a window or accessed/substituted drag data')
    report.require(found and mark > 0, 'Unknown native consumer pre-press boundary')
    report.result['preGestureChooserActivation'] = setup


def bus_checks(files, scenario, ready, session, report):
    messages = a.bus_messages(files, report); owner = ready.get('owner'); caller = scenario.get('caller'); controller = scenario.get('controllerCaller')
    replies = {}; seen = set()
    for row in messages:
        if 'serial' in row and row['sender'] != a.BUS:
            key = (row['sender'], row['serial']); report.require(key not in seen, 'Ambiguous reused D-Bus serial'); seen.add(key)
        if row['kind'] in ('method return', 'error'): replies.setdefault((row['destination'], row.get('reply_serial')), []).append(row)
    def answer(call, sender, optional=False):
        rows = replies.get((call['sender'], call.get('serial')), [])
        if not rows and optional: return None
        row = a.only(rows)
        report.require(len(rows) == 1 and row.get('sender') == sender and row.get('kind') == 'method return' and row.get('line', 0) > call['line'], 'Missing, refused, foreign or ambiguous native reply', {'call': call, 'replies': rows})
        return row
    methods = {}; native_reads = {'ListWindows': [], 'GetLayout': []}
    for call in messages:
        if call['kind'] != 'method call' or (call.get('interface') != a.SERVICE and call.get('path') != a.OBJECT): continue
        member = call.get('member')
        if call.get('interface') == 'org.freedesktop.DBus.Introspectable' and member == 'Introspect':
            report.require(call['destination'] == owner, 'Foreign native introspection'); continue
        report.require(call.get('interface') == a.SERVICE and call.get('path') == a.OBJECT and call['destination'] == owner and
                       member in ('BeginPortal', 'CancelPortal', 'ListWindows', 'GetLayout'), 'Unexpected native mutation/fallback', call)
        reply = answer(call, owner, member == 'CancelPortal'); methods.setdefault(member, []).append((call, reply))
        if member in ('BeginPortal', 'CancelPortal'): report.require(call['sender'] == caller, 'Native control from a different caller')
        if member in native_reads:
            rows = a.bus_layout(reply or {})
            report.require(rows is not None and a.bus_flat(call, []) == [], 'Incomplete native geometry reply')
            native_reads[member].append({'call': call, 'reply': reply, 'rows': rows})
    begins = methods.get('BeginPortal', []); refused = scenario.get('outcome') == 'refused'; delivered = scenario.get('outcome') == 'delivered'
    report.fact('oneActualAdmission', len(begins) == 1 and a.bus_flat(begins[0][0], ['int32'] * 4) == scenario.get('beginRect') and
                a.bus_flat(begins[0][1] or {}, ['boolean']) == [not refused], 'Not exactly one real WL-1 BeginPortal grant/refusal')
    signals = [r for r in messages if r['kind'] == 'signal' and (r.get('interface') == a.SERVICE or r.get('path') == a.OBJECT)]
    for row in signals:
        report.require(row['sender'] == owner and row.get('interface') == a.SERVICE and row.get('path') == a.OBJECT, 'Synthetic or foreign native signal')
    events = {name: [r for r in signals if r.get('member') == name] for name in ('DragStarted', 'DragEnded', 'PortalDropped', 'PortalClosed')}
    start, end = a.only(events['DragStarted']), a.only(events['DragEnded'])
    start_args = a.bus_flat(start, ['string'])
    report.require(len(events['DragStarted']) == len(events['DragEnded']) == 1 and start_args and a.MIME in start_args[0] and
                   a.bus_flat(end, []) == [] and start.get('line', 0) < end.get('line', 0), 'No one original native drag lifetime')
    final = a.mapping(a.mapping(scenario.get('stages')).get('released')); cons = a.mapping(final.get('consumer'))
    report.require(len(events['PortalClosed']) == cons.get('closes') and all(a.bus_flat(r, []) == [] for r in events['PortalClosed']), 'Consumer closure count lacks native signals')
    if delivered:
        drop = a.only(events['PortalDropped'])
        report.require(len(events['PortalDropped']) == 1 and a.bus_flat(drop, ['string', 'boolean']) == [scenario.get('targetUuid'), True] and
                       start.get('line', 0) < drop.get('line', 0) < end.get('line', 0), 'No actual requested-target successful drop signal')
    elif scenario.get('outcome') == 'not-offered':
        report.require(len(events['PortalDropped']) == 1 and a.bus_flat(a.only(events['PortalDropped']), ['string', 'boolean']) == ['', False],
                       'Cancel notification must have an empty destination and accepted=false')
    else:
        report.require(not events['PortalDropped'], 'Unexpected drop notification for a closed or refused admission')
    boundaries = {}
    for label, stage in a.mapping(scenario.get('stages')).items():
        marker = a.mapping(stage.get('boundary'))
        rows = [r for r in messages if r['kind'] == 'signal' and r.get('sender') == controller and r.get('serial') == marker.get('serial') and
                r.get('interface') == BOUNDARY and r.get('path') == '/org/gxde/F132/GridFirst' and r.get('member') == 'Observed' and
                a.bus_flat(r, ['string', 'string']) == [label, marker.get('token')]]
        report.require(a.unique(controller) and marker.get('sender') == controller and marker.get('stage') == label and len(rows) == 1, label + ': missing original observer boundary')
        if not rows: continue
        boundary = boundaries[label] = rows[0]
        for field, member in (('windows', 'ListWindows'), ('layout', 'GetLayout')):
            reads = [r for r in native_reads[member] if r['call']['sender'] == controller and r['reply'].get('line', 0) < boundary['line']]
            report.require(bool(reads) and reads[-1]['rows'] == stage.get(field), label + ': no preceding actual owner ' + member + ' readback')
    if len(begins) == 1:
        call, reply = begins[0]
        report.require(start.get('line', 0) < a.mapping(boundaries.get('sourceHeld')).get('line', 0) < call['line'] < reply.get('line', 0) < a.mapping(boundaries.get('admission')).get('line', 0), 'Begin was not issued inside the original source-held interval')
    ordered = ['beforePress', 'sourceHeld', 'admission']
    if not refused: ordered += ['gridBefore', 'beforeCross', 'beforeCapture', 'beforeCaptureEnd', 'afterCross', 'afterSettledStart', 'afterSettled', 'afterCapture', 'afterCaptureEnd']
    ordered += ['gridSelected'] if delivered else ['beforeCancel', 'beforeRelease']
    ordered += ['released']
    report.require(all(a.mapping(boundaries.get(x)).get('line', 0) < a.mapping(boundaries.get(y)).get('line', 0) for x, y in zip(ordered, ordered[1:])), 'Native observation stages are out of order')
    cancels = methods.get('CancelPortal', [])
    report.require(len(cancels) <= 1 and all(a.bus_flat(call, []) == [] and (reply is None or a.bus_flat(reply, []) == []) for call, reply in cancels), 'Repeated or malformed cancellation')
    if delivered:
        report.require(all(call['line'] > end.get('line', 0) for call, _ in cancels), 'Positive was cancelled before its native terminal')
    elif scenario.get('outcome') == 'not-offered':
        drop_notice = a.only(events['PortalDropped'])
        report.require(len(cancels) == 1 and a.mapping(boundaries.get('beforeCancel')).get('line', 0) < cancels[0][0]['line']
                       < drop_notice.get('line', 0) < a.mapping(boundaries.get('beforeRelease')).get('line', 0),
                       'No ordered CancelPortal / empty false notification before the neutral release')
    elif refused:
        report.require(not cancels, 'Refused admission nevertheless acquired cancellation authority')
    if scenario.get('outcome') == 'closed':
        report.require(any(a.mapping(boundaries.get('beforeCross')).get('line', 0) < r['line'] < a.mapping(boundaries.get('afterSettled')).get('line', 0) for r in events['PortalClosed']), 'Closed outcome lacks a native closure while crossing')
    elif not refused:
        live = a.mapping(boundaries.get('gridSelected' if delivered else 'afterCaptureEnd')).get('line', 0)
        report.require(all(r['line'] > live for r in events['PortalClosed']) and end.get('line', 0) > live, 'Original grant/lifetime ended before inspected selection or negative observation')
    barriers = []
    for marker in session.get('barriers', []):
        rows = [r for r in messages if r['kind'] == 'signal' and r['sender'] == a.mapping(session.get('bus')).get('observer') == marker.get('sender') and
                r.get('path') == '/org/gxde/F132/Barrier' and r.get('interface') == 'org.gxde.F132.Barrier' and r.get('member') == marker.get('member') and
                r.get('serial') == marker.get('serial') and a.bus_flat(r, ['string']) == [marker.get('token')]]
        report.require(marker.get('observed') is True and len(rows) == 1, 'Missing original monitor barrier')
        barriers += rows
    report.require([r.get('member') for r in barriers] == ['Ready', 'Final', 'Drained'] and barriers[0]['line'] < start.get('line', 0) < end.get('line', 0) < barriers[1]['line'] < barriers[2]['line'], 'Incomplete bus monitor lifetime')
    ready_line = barriers[0]['line'] if len(barriers) == 3 else 0; final_line = barriers[1]['line'] if len(barriers) == 3 else 0
    bindings = {'owner': [], 'pid': [], 'caller': [], 'controller': []}
    diagnostic_calls = {}
    for call in messages:
        if call['kind'] == 'signal' and call['sender'] == a.BUS and call.get('member') == 'NameOwnerChanged':
            args = a.bus_flat(call, ['string'] * 3)
            if args and args[0] == a.SERVICE and call['line'] < final_line: report.require(args[2] == owner, 'Native owner changed during capture')
        if call['kind'] != 'method call': continue
        member = call.get('member'); args = a.bus_flat(call, ['string'])
        if call['destination'] == a.BUS and call.get('interface') == a.BUS and call.get('path') == a.BUS_OBJECT:
            key = None
            if member == 'GetNameOwner' and args == [a.SERVICE]: key, expected, types = 'owner', [owner], ['string']
            elif member == 'GetConnectionUnixProcessID' and args == [owner]: key, expected, types = 'pid', [ready.get('compositorPid')], ['uint32']
            elif member == 'GetConnectionUnixProcessID' and args == [caller]: key, expected, types = 'caller', [cons.get('pid')], ['uint32']
            elif member == 'GetConnectionUnixProcessID' and args == [controller]: key, expected, types = 'controller', [scenario.get('controllerPid')], ['uint32']
            if key:
                reply = answer(call, a.BUS); report.require(a.bus_flat(reply or {}, types) == expected, 'Wrong bus-authenticated ' + key); bindings[key].append((call, reply))
        if call['sender'] not in (caller, controller): continue
        before = call['line'] < start.get('line', 0); after = call['line'] > end.get('line', 0)
        desktop = before and call['destination'] == 'org.freedesktop.portal.Desktop' and call.get('path') == '/org/freedesktop/portal/desktop'
        version = desktop and call.get('interface') == 'org.freedesktop.DBus.Properties' and member == 'Get' and a.bus_flat(call, ['string', 'string']) == ['org.freedesktop.portal.Screenshot', 'version']
        registration = desktop and call.get('interface') == 'org.freedesktop.host.portal.Registry' and member == 'Register' and a.bus_flat(call, ['string', 'array']) == [CHOOSER, []]
        daemon = call['destination'] == a.BUS and call.get('path') == a.BUS_OBJECT and call.get('interface') == a.BUS
        if version or registration: diagnostic_calls[(call['sender'], call['serial'])] = (call, 'ServiceUnknown')
        elif before and daemon and member == 'GetNameOwner' and args == ['org.a11y.Bus']: diagnostic_calls[(call['sender'], call['serial'])] = (call, 'NameHasNoOwner')
        elif after and daemon and member == 'RemoveMatch' and args: diagnostic_calls[(call['sender'], call['serial'])] = (call, 'MatchRuleNotFound')
        report.require(member != 'StartServiceByName' and (call['destination'] in (a.BUS, owner) or version or registration), 'Activation or replacement endpoint used')
    for row in messages:
        if row['kind'] != 'error' or row['destination'] not in (caller, controller): continue
        diagnostic = diagnostic_calls.get((row['destination'], row.get('reply_serial')))
        report.require(diagnostic and row['sender'] == a.BUS and row.get('error_name') == a.BUS + '.Error.' + diagnostic[1] and
                       row['line'] > diagnostic[0]['line'], 'Unattributed error must not become a passing refusal', row)
    for key in ('owner', 'pid'):
        report.require(any(ready_line < call['line'] < reply.get('line', 0) < start.get('line', 0) for call, reply in bindings[key]) and
                       any(end.get('line', 0) < call['line'] < reply.get('line', 0) < final_line for call, reply in bindings[key]), 'Missing before/after native ' + key + ' binding')
    for key in ('caller', 'controller'):
        report.require(any(call['line'] < reply.get('line', 0) < start.get('line', 0) for call, reply in bindings[key]), 'Missing original ' + key + ' PID binding')
    for member in native_reads:
        report.require(any(r['rows'] == [] and r['reply'].get('line', 0) < start.get('line', 0) for r in native_reads[member]), 'Missing initially empty native ' + member)
    report.result['bus'] = {'portalMethods': methods, 'signals': signals, 'boundaries': boundaries, 'nativeReads': native_reads, 'bindings': bindings, 'barriers': barriers}


def audit(root='/evidence'):
    report = a.Report(); files = a.Evidence(root, report)
    scenario = files.json('scenario.json'); ready = files.json('native-ready.json'); session = files.json('session.json')
    report.result.update(mode=scenario.get('mode'), outcome=scenario.get('outcome'), migration=scenario.get('migration'), delivery=scenario.get('delivery'),
                         originalScenarioErrors={k: scenario[k] for k in ('error', 'errorType', 'cleanupErrors') if k in scenario},
                         originalSupervisorErrors=session.get('errors'), originalEvidenceError=scenario.get('error'))
    report.require(scenario.get('passed') is True and not any(k in scenario for k in ('error', 'errorType', 'cleanupErrors')), 'Original scenario failure is never reclassified as a verified negative', scenario.get('error'))
    try:
        a.provenance(scenario, ready, session, report)
        inputs = a.mapping(session.get('inputs')); policy = a.mapping(session.get('policy'))
        report.require(set(inputs) == INPUTS and all(isinstance(v, str) and re.fullmatch('[0-9a-f]{64}', v) for v in inputs.values()) and
                       inputs.get('/gx/usr/bin/gxde-wlcom') == '4831f4d763e742227c7b5acdabba3ab5e709459b6b409178e7292199dc373466' and
                       inputs.get('/lab/usr/bin/labwc') == '0314bd2f3e2d1ccfdba772fce6f8433c42a1178789bdca1df2ab18f8c236f32d', 'Incomplete/changed mode-specific native input attestation')
        report.require(policy.get('nativePermissionPolicyModified') is False and policy.get('reloaded') is False and
                       policy.get('activationDirectories') == [] and policy.get('authentication') == ['EXTERNAL'], 'Permission or activation boundary changed')
        states_and_geometry(scenario, ready, report)
        raw_receipts(files, scenario, report)
        traces = {}
        for role in ('source', 'target', 'pointer'):
            trace = GridTrace(role, a.mapping(scenario.get('releaseMarks')).get(role), a.mapping(scenario.get('pressMarks')).get(role), report)
            trace.read(files); traces[role] = trace
        wire_checks(traces, scenario, report)
        consumer_wire(files, scenario, report)
        capture_checks(files, scenario, report)
        bus_checks(files, scenario, ready, session, report)
    except (OSError, ValueError, TypeError, KeyError, IndexError, UnicodeError) as error:
        report.require(False, 'Incomplete or inconsistent grid-first evidence: ' + type(error).__name__ + ': ' + str(error))
    report.result['errorCount'] = report.failures
    report.result['passed'] = report.failures == 0
    report.result['boundedVerifiedNegative'] = report.failures == 0 and scenario.get('outcome') in ('not-offered', 'closed', 'refused')
    report.result['limits'] += ['Only the two private nested outputs at the measured scales; not a physical display test.', 
                               'A not-offered/closed result covers the recorded stable interval only, not future compositor behavior.',
                               'A refused admission does not exercise grid migration. No failed/partial delivery is accepted as a negative.',
                               'Seat location is derived from native source-side cursor inclusion and a translated destination-side cursor/drag marker, not requested coordinates alone.']
    return report.result


def main():
    if len(sys.argv) > 2: return 64
    root = Path(sys.argv[1]) if len(sys.argv) == 2 else Path('/evidence')
    result = audit(root)
    fd = os.open(root / 'audit.json', os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        json.dump(result, stream, indent=2, ensure_ascii=True, allow_nan=False); stream.write('\n')
    print(json.dumps({k: result.get(k) for k in ('passed', 'errorCount', 'outcome', 'migration', 'delivery', 'boundedVerifiedNegative', 'originalEvidenceError')}))
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
