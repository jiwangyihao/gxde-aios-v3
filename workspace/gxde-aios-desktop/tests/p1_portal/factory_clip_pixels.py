#!/usr/bin/env python3
"""Compare raw first-PNG Portal captures; never launch a GUI or write an image.

compare_reports(baseline_paths, candidate_paths) accepts four report.json paths
per build (light/dark x short/normal), returning passed, failed, or rejected.
The CLI has the same inputs, plus optional --output for its JSON measurement.
States initial/scrolled contain image (a client PNG basename), pngSha256, client
and native-screen rects. Also required: theme, size, devicePixelRatio, and each
state's measured 添加文本 header button, five first-PNG actions, notice, footer
checkbox and pin. The conservative visible-control band uses the measured
header bottom / notice top, inset by the layout's six logical pixels of space;
it is not presented as an AT-SPI measurement of the viewport itself.

Only raw pixel comparisons establish paint. Geometry selects and translates
ROIs, never establishes success. The normal baseline supplies both full glyphs
and unoccluded fixed rows. A scrolled short baseline can retain stale pixels;
it is not a clean reference. Changes outside the projected glyph strokes must
be zero, including around the legitimate label, checkbox and pin.

Foreground means nearer the measured glyph foreground than its modal background
in squared RGB distance (the 50% coverage decision), not a tuned RGB cutoff.
The AT-SPI origin can differ from the raster origin by one logical pixel.
Register a whole glyph once, never individual strokes. For fixed controls,
use independent non-glyph ink to register the normal reference row.
The layout/path constants below are from DeskActionTile.qml, AppGlyph.qml,
ShellMetrics.js and Glyphs.js, in logical pixels / the artwork's 24-unit grid.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import hashlib
import io
import json
import math
from pathlib import Path

from PIL import Image, UnidentifiedImageError

ACTIONS = {
    'copy_original': ('复制原件', 'copy_original'),
    'copy_name': ('复制名称', 'copy_name'),
    'copy_path': ('复制文件路径', 'copy_path'),
    'open': ('用默认应用打开', 'open'),
    'save_as': ('图片另存为', 'save_as'),
}
# Separate polylines preserve move-to gaps; no image is rendered from these.
STROKES = {
    'copy': (((8, 8), (20, 8), (20, 21), (8, 21), (8, 8)),
             ((5, 16), (3, 16), (3, 3), (15, 3), (15, 5))),
    'portal': (((4, 4), (17, 4), (17, 8)),
               ((4, 4), (4, 20), (17, 20), (17, 16)),
               ((9, 12), (21, 12)), ((17, 8), (21, 12), (17, 16))),
    'folder': (((3, 7), (3, 5), (9, 5), (11, 7), (21, 7), (21, 19), (3, 19), (3, 7)),),
}
POSES = ('initial', 'scrolled')
THEMES = ('light', 'dark')
SIZES = ('short', 'normal')


class EvidenceError(ValueError):
    """Missing, unbound, mismatched or ineligible evidence cannot pass."""


def require(condition, message):
    if not condition:
        raise EvidenceError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def rectangle(value):
    require(isinstance(value, (list, tuple)) and len(value) == 4
            and all(type(n) is int for n in value) and value[2] > 0 and value[3] > 0,
            f'Expected a positive native-pixel rectangle, got {value!r}')
    return tuple(value)


def inside(inner, outer):
    x, y, w, h = inner
    a, b, c, d = outer
    return a <= x and b <= y and x + w <= a + c and y + h <= b + d


def points(rect):
    x, y, w, h = rect
    return ((u, v) for v in range(y, y + h) for u in range(x, x + w))


def contains(rect, point):
    x, y, w, h = rect
    u, v = point
    return x <= u < x + w and y <= v < y + h


def expand(mask, radius=1):
    offsets = range(-radius, radius + 1)
    return {(x + dx, y + dy) for x, y in mask for dx in offsets for dy in offsets}


def rgb_distance(a, b):
    return sum((x - y) ** 2 for x, y in zip(a, b))


def segment_distance(point, start, end):
    x, y = point
    a, b = start
    dx, dy = end[0] - a, end[1] - b
    t = max(0, min(1, ((x - a) * dx + (y - b) * dy) / (dx * dx + dy * dy)))
    return (x - a - t * dx) ** 2 + (y - b - t * dy) ** 2


@dataclass
class Frame:
    image: Image.Image
    path: Path
    sha256: str
    client: tuple
    rects: dict
    names: dict
    scale: float

    def native(self, rect):
        x, y, w, h = rect
        return [x + self.client[0], y + self.client[1], w, h]

    def pixels(self):
        return self.image.load()

    def control_band(self):
        x, bottom, width, _ = self.rects['notice']
        _, y, _, height = self.rects['header']
        gap = math.ceil(6 * self.scale)
        top = y + height + gap
        return x, top, width, bottom - gap - top

    def describe(self):
        return {'image': str(self.path), 'pngSha256': self.sha256,
                'client': list(self.client), 'devicePixelRatio': self.scale,
                'rects': {key: self.native(rect) for key, rect in self.rects.items()},
                'accessibleNames': self.names,
                'conservativeVisibleControlBand': self.native(self.control_band())}


def load_reports(paths):
    reports = {}
    images = {}
    for path in paths:
        path = Path(path).resolve(strict=True)
        raw = path.read_bytes()
        report = json.loads(raw)
        require(report.get('status') == 'passed' and report.get('exitCode') == 0,
                f'{path}: window observation did not complete successfully')
        key = (report.get('theme'), report.get('size'))
        require(key in {(theme, size) for theme in THEMES for size in SIZES},
                f'{path}: unknown theme/size {key}')
        require(key not in reports, f'Duplicate report for {key}')
        scale = report.get('devicePixelRatio')
        require(type(scale) in (int, float) and math.isfinite(scale) and scale > 0,
                f'{path}: missing measured devicePixelRatio')
        states = report.get('states', {})
        require(all(pose in states for pose in POSES), f'{path}: initial/scrolled required')
        frames = {}
        for pose in POSES:
            state = states[pose]
            name = state.get('image')
            require(isinstance(name, str) and Path(name).name == name and name.endswith('.png'),
                    f'{path}/{pose}: image must be a client PNG basename')
            image_path = path.parent / name
            if image_path not in images:
                encoded = image_path.read_bytes()
                image = Image.open(io.BytesIO(encoded))
                require(image.format == 'PNG' and image.mode in ('RGB', 'RGBA'),
                        f'{image_path}: expected RGB/RGBA PNG')
                image.load()
                if image.mode == 'RGBA':
                    require(image.getchannel('A').getextrema() == (255, 255),
                            f'{image_path}: transparent pixels are not screen evidence')
                    image = image.convert('RGB')
                images[image_path] = image, digest(encoded)
            image, sha256 = images[image_path]
            require(state.get('pngSha256') == sha256, f'{path}/{pose}: PNG digest mismatch or absent')
            client = rectangle(state.get('client'))
            require(image.size == client[2:], f'{image_path}: PNG is not a 1:1 native client crop')
            raw_rects = state.get('rects', {})
            footer_name = '拖动时自动弹出传送门'
            require(footer_name in raw_rects,
                    f'{path}/{pose}: missing measured auto-popup checkbox {footer_name}')
            aliases = dict(ACTIONS)
            aliases.update(notice=('notice',) + tuple(n for n in raw_rects if n.startswith('已保存到暂存区')),
                           footer=(footer_name, 'footer'), pin=('固定传送门面板',), header=('添加文本',))
            rects, names = {}, {}
            for control, options in aliases.items():
                matches = [n for n in options if n in raw_rects]
                require(matches, f'{path}/{pose}: missing measured {control} rectangle')
                native = rectangle(raw_rects[matches[0]])
                require(all(rectangle(raw_rects[n]) == native for n in matches),
                        f'{path}/{pose}: conflicting aliases for {control}')
                rects[control] = (native[0] - client[0], native[1] - client[1], *native[2:])
                names[control] = matches
            nx, ny, nw, nh = rects['notice']
            fx, fy, fw, fh = rects['footer']
            require(nx + nw <= fx or fx + fw <= nx or ny + nh <= fy or fy + fh <= ny,
                    f'{path}/{pose}: notice and footer rectangles overlap')
            frame = Frame(image, image_path, sha256, client, rects, names, float(scale))
            for control in ('notice', 'footer', 'pin', 'header'):
                require(inside(rects[control], (0, 0, *image.size)),
                        f'{image_path}: {control} is cropped by the screenshot')
            band = rectangle(frame.control_band())
            for control in ('notice', 'footer', 'pin'):
                require(rects[control][1] >= band[1] + band[3],
                        f'{image_path}: {control} overlaps the visible-control band')
            frames[pose] = frame
        sample = report['sample']['sha256']
        require(isinstance(sample, str) and len(sample) == 64, f'{path}: no source PNG digest')
        reports[key] = {'path': str(path), 'reportSha256': digest(raw), 'sample': sample, 'frames': frames}
    require(set(reports) == {(theme, size) for theme in THEMES for size in SIZES},
            'Exactly light/dark x short/normal reports are required for each build')
    require(len({entry['sample'] for entry in reports.values()}) == 1,
            'Different source PNGs within the same build')
    return reports


def glyph_origin(frame, action):
    x, y, _, h = frame.rects[action]
    return x + 8 * frame.scale, y + (h - 18 * frame.scale) / 2


@dataclass
class Template:
    frame: Frame
    action: str
    box: tuple
    mask: set
    foreground: tuple
    background: tuple

    registration: tuple
    def project(self, frame):
        a, b = glyph_origin(self.frame, self.action)
        x, y = glyph_origin(frame, self.action)
        dx, dy = round(x - a), round(y - b)
        return {(u + dx, v + dy) for u, v in self.mask}

    def describe(self):
        return {'image': str(self.frame.path), 'pngSha256': self.frame.sha256,
                'button': self.frame.native(self.frame.rects[self.action]),
                'glyphBox': self.frame.native(self.box), 'corePixels': len(self.mask),
                'coreMaskSha256': digest(json.dumps(sorted(self.mask)).encode()),
                'wholeGlyphRegistrationNativePx': list(self.registration),
                'foregroundRGB': self.foreground, 'backgroundRGB': self.background}


def translated(points_, dx, dy):
    return {(x + dx, y + dy) for x, y in points_}


def offsets(radius):
    return sorted(((x, y) for x in range(-radius, radius + 1) for y in range(-radius, radius + 1)),
                  key=lambda o: (o[0] ** 2 + o[1] ** 2, o))


def template(frame, action):
    require(inside(frame.rects[action], frame.control_band()),
            f'{frame.path}: positive control {action} is clipped or outside the conservative visible band')
    x, y = glyph_origin(frame, action)
    side = 18 * frame.scale
    box = (math.floor(x), math.floor(y), math.ceil(x + side) - math.floor(x),
           math.ceil(y + side) - math.floor(y))
    require(inside(box, frame.rects[action]), f'{frame.path}: {action} cannot contain a full glyph')
    pixels = frame.pixels()
    colors = Counter(pixels[p] for p in points(box))
    background = colors.most_common(1)[0][0]
    foreground = max(colors, key=lambda color: rgb_distance(color, background))
    require(max(abs(a - b) for a, b in zip(background, foreground)) > 1,
            f'{frame.path}: {action} has no glyph contrast beyond a channel quantization step')
    mask = {p for p in points(box)
            if rgb_distance(pixels[p], foreground) < rgb_distance(pixels[p], background)}
    kind = 'copy' if action.startswith('copy_') else {'open': 'portal', 'save_as': 'folder'}[action]
    unit = side / 24
    lines = [((x + a[0] * unit, y + a[1] * unit), (x + b[0] * unit, y + b[1] * unit))
             for polyline in STROKES[kind] for a, b in zip(polyline, polyline[1:])]
    distances = {p: min(segment_distance((p[0] + .5, p[1] + .5), a, b) for a, b in lines)
                 for p in points(box)}
    # A pixel centre within half a pixel diagonal witnesses the original path.
    spine = {p for p, distance in distances.items() if distance <= .5}
    envelope = {p for p, distance in distances.items() if distance <= (1.8 * unit / 2 + 1) ** 2}
    # AT-SPI rounds positions in logical pixels before the observer scales
    # them back. Correct only a rigid offset within that rounding bound.
    for dx, dy in offsets(math.ceil(frame.scale)):
        aligned = translated(mask, -dx, -dy)
        if aligned and spine and aligned <= envelope and spine <= expand(aligned):
            return Template(frame, action, box, mask, foreground, background, (dx, dy))
    raise EvidenceError(f'{frame.path}: {action} lacks a complete, isolated {kind} stroke positive control')


def compare_masks(reference, observed):
    expected = reference.project(observed.frame)
    # Match the entire measured silhouette, including every pen-up gap.
    # Pick one offset for the two masks; do not independently move segments.
    observed_expanded = expand(observed.mask)
    def loss(offset):
        aligned = translated(expected, *offset)
        return len(aligned - observed_expanded) + len(observed.mask - expand(aligned))
    shift = min(offsets(math.ceil(observed.frame.scale)), key=loss)
    aligned = translated(expected, *shift)
    missing = aligned - observed_expanded
    added = observed.mask - expand(aligned)
    return {'reference': reference.describe(), 'observed': observed.describe(),
            'wholeMaskTranslationNativePx': list(shift),
            'missingCorePixelsBeyondOneNativePixel': len(missing),
            'unexpectedCorePixelsBeyondOneNativePixel': len(added),
            'passed': not missing and not added}


def changed(first, second, rect):
    a, b = first.pixels(), second.pixels()
    return {p for p in points(rect) if a[p] != b[p]}


def roi_digest(frame, rect):
    pixels = frame.pixels()
    return digest(bytes(channel for point in points(rect) for channel in pixels[point]))


def compare_region(name, frames, control, templates):
    baseline, baseline_scrolled, candidate, candidate_scrolled = frames
    rect = baseline.rects[name]
    require(all(frame.rects[name] == rect for frame in frames), f'{name}: fixed ROI moved')
    normal_rect = control.rects[name]
    require(rect[2:] == normal_rect[2:], f'{name}: normal reference control size differs')
    bp, cp, np = baseline.pixels(), candidate.pixels(), control.pixels()
    support, projected = set(), {}
    for action, source in templates.items():
        glyph = source.project(baseline)
        core = {p for p in glyph if contains(rect, p)}
        if core:
            band = {p for p in expand(glyph, 2) if contains(rect, p)}
            support.update(band)
            projected[action] = core, band, source
    require(projected, f'{name}: no measured glyph projects into the fixed row')
    outside = set(points(rect)) - support
    background = Counter(bp[q] for q in outside).most_common(1)[0][0]
    anchors = [q for q in outside if bp[q] != background]
    require(anchors, f'{name}: no legitimate fixed-row ink to register against')
    x0, y0 = normal_rect[0] - rect[0], normal_rect[1] - rect[1]
    def register(shift):
        dx, dy = x0 + shift[0], y0 + shift[1]
        return sum(bp[x, y] != np[x + dx, y + dy] for x, y in anchors)
    shift = min(offsets(1), key=register)
    require(register(shift) < len(anchors), f'{name}: independent fixed-row registration failed')
    dx, dy = x0 + shift[0], y0 + shift[1]
    # A one-native-pixel neighbourhood accounts for raster phase at text
    # edges. Uniform background pixels must match the normal reference exactly.
    bounds = {}
    neighbors = offsets(1)
    for x, y in support:
        colors = [np[x + dx + i, y + dy + j] for i, j in neighbors]
        bounds[x, y] = tuple((min(ch), max(ch)) for ch in zip(*colors))
    def discrepant(pixels):
        return {q for q, channels in bounds.items()
                if any(not lo <= v <= hi for v, (lo, hi) in zip(pixels[q], channels))}
    before, after = discrepant(bp), discrepant(cp)
    changes = changed(baseline, candidate, rect)
    controls, explained = {}, set()
    for action, (core, band, source) in projected.items():
        uniform = {q for q in core if all(lo == hi for lo, hi in bounds[q])}
        require(uniform and before & uniform,
                f'{name}/{action}: no independent positive baseline spill on uniform reference pixels')
        toward_ink = {q for q in changes & band if rgb_distance(bp[q], source.foreground)
                      < rgb_distance(cp[q], source.foreground)}
        # An antialiased glyph composited over bright label ink need not be
        # closer to its standalone foreground. Require exact clean-reference
        # RGB for any change the foreground test does not explain.
        restored = {(x, y) for x, y in (changes & band) - toward_ink
                    if cp[x, y] == np[x + dx, y + dy]}
        explained.update(toward_ink | restored)
        controls[action] = {'source': source.describe(), 'uniformCorePixels': len(uniform),
                            'baselineContaminatedUniformCore': len(before & uniform),
                            'candidateContaminatedUniformCore': len(after & uniform),
                            'removedInkPixels': len(toward_ink), 'exactReferenceRestorations': len(restored)}
    motion = changed(candidate, candidate_scrolled, rect)
    return {'region': name, 'rect': baseline.native(rect), 'reference': control.describe(),
            'controls': controls, 'registrationOffsetNativePx': shift, 'registrationAnchors': len(anchors),
            'rgbRoiSha256': [roi_digest(frame, rect) for frame in frames],
            'baselineScrollChangedPixels': len(changed(baseline, baseline_scrolled, rect)),
            'baselineInconsistentWithCleanControl': len(before), 'candidateResidual': len(after),
            'removedPixels': len(changes), 'changesOutsideGlyphs': len(changes - support),
            'unexplainedChangedPixels': len(changes - explained), 'candidateScrollChangedPixels': len(motion),
            'passed': bool(before and changes and not (after or changes - explained or motion))}


def compare_theme(theme, baseline_reports, candidate_reports):
    builds = [baseline_reports, candidate_reports]
    frames = [[build[(theme, size)]['frames'] for size in SIZES] for build in builds]
    all_frames = [frame for build in frames for size in build for frame in size.values()]
    require(all(frame.scale == all_frames[0].scale for frame in all_frames),
            f'{theme}: display-pixel scales differ')
    for size_index, size in enumerate(SIZES):
        reference = frames[0][size_index]['initial']
        require(all(frame.image.size == reference.image.size
                    for build in frames for frame in build[size_index].values()),
                f'{theme}/{size}: native client dimensions differ')
        for pose in POSES:
            a, b = (build[size_index][pose] for build in frames)
            require(a.rects == b.rects, f'{theme}/{size}/{pose}: same-state control rectangles differ')
    short = [build[0] for build in frames]
    for build in short:
        first, last = (build[pose] for pose in POSES)
        for name in ('notice', 'footer', 'pin', 'header'):
            require(first.rects[name] == last.rects[name], f'{theme}/{name}: fixed geometry moved during scroll')
        deltas = []
        for action in ACTIONS:
            x, y, w, h = first.rects[action]
            a, b, c, d = last.rects[action]
            require((x, w, h) == (a, c, d), f'{theme}/{action}: scrolling changed button layout')
            deltas.append(b - y)
        require(max(deltas) < 0 and max(deltas) - min(deltas) <= 1,
                f'{theme}: no common upward body-scroll displacement in native pixels')
    references, checks = [], {}
    for index, build in enumerate(frames):
        label = ('baseline', 'candidate')[index]
        normal = {action: template(build[1]['initial'], action) for action in ACTIONS}
        scrolled = {action: template(build[0]['scrolled'], action) for action in ACTIONS}
        references.append(normal)
        checks[label] = {action: {
            'normalScrolled': compare_masks(normal[action], template(build[1]['scrolled'], action)),
            'shortScrolled': compare_masks(normal[action], scrolled[action])} for action in ACTIONS}
        for action, reference in normal.items():
            first = build[0]['initial']
            if inside(first.rects[action], first.control_band()):
                checks[label][action]['shortInitial'] = compare_masks(reference, template(first, action))
    checks['acrossBuilds'] = {action: compare_masks(references[0][action], references[1][action])
                             for action in ACTIONS}
    fixed = [short[0]['initial'], short[0]['scrolled'], short[1]['initial'], short[1]['scrolled']]
    normal_baseline = frames[0][1]['initial']
    regions = {name: compare_region(name, fixed, normal_baseline, references[0]) for name in ('notice', 'footer')}
    # The separately named pin is a stationary legitimate control, not factory ink.
    pin = fixed[0].rects['pin']
    pin_changes = [len(changed(fixed[1], frame, pin)) for frame in (fixed[0], fixed[2], fixed[3])]
    positives_pass = all(comparison['passed'] for label in ('baseline', 'candidate')
                         for poses in checks[label].values() for comparison in poses.values())
    positives_pass &= all(check['passed'] for check in checks['acrossBuilds'].values())
    return {'status': 'passed' if positives_pass and all(r['passed'] for r in regions.values())
            and not any(pin_changes) else 'failed',
            'devicePixelRatio': fixed[0].scale,
            'shortScrollDeltaNativePixels': {action: fixed[1].rects[action][1] - fixed[0].rects[action][1]
                                             for action in ACTIONS},
            'positiveControls': checks, 'regions': regions,
            'pin': {'nativeRects': [frame.native(pin) for frame in fixed],
                    'pixelsChangedFromBaselineScrolled': pin_changes}}


def compare_reports(baseline_paths, candidate_paths):
    """Return auditable measurements; rejected/incomplete evidence never passes."""
    result = {'schema': 'portal.factory-clip-pixels.v1', 'status': 'rejected',
              'pixelSemantics': {
                  'coordinates': 'Native screen pixels; client origins subtracted, no image scaling.',
                  'mask': 'Nearest measured foreground vs modal background in squared RGB distance.',
                  'maskToleranceNativePixels': 1,
                  'strokeSupportRadiusNativePixels': 2,
                  'strokeSupportRadiusReason': 'One registration pixel plus one antialias-fringe pixel.',
                  'fixedRows': 'Register the clean normal baseline by unrelated control ink; both short candidate poses must agree exactly.',
                  'roiFrameOrder': ['baseline.initial', 'baseline.scrolled',
                                    'candidate.initial', 'candidate.scrolled'],
                  'scope': 'First synthetic PNG only; both schemes and both sizes required.'},
              'inputs': {}, 'themes': {}}
    errors = (EvidenceError, OSError, json.JSONDecodeError, UnidentifiedImageError)
    try:
        baseline, candidate = load_reports(baseline_paths), load_reports(candidate_paths)
        require(next(iter(baseline.values()))['sample'] == next(iter(candidate.values()))['sample'],
                'Candidate and baseline do not use the same source PNG')
    except errors as error:
        result['rejection'] = str(error)
        return result
    for label, reports in (('baseline', baseline), ('candidate', candidate)):
        result['inputs'][label] = {f'{theme}/{size}': {
            'report': report['path'], 'reportSha256': report['reportSha256'],
            'states': {pose: frame.describe() for pose, frame in report['frames'].items()}}
            for (theme, size), report in reports.items()}
    for theme in THEMES:
        try:
            result['themes'][theme] = compare_theme(theme, baseline, candidate)
        except errors as error:
            result['themes'][theme] = {'status': 'rejected', 'rejection': str(error)}
    statuses = {item['status'] for item in result['themes'].values()}
    result['status'] = 'rejected' if 'rejected' in statuses else 'failed' if 'failed' in statuses else 'passed'
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', nargs='+', required=True, type=Path, metavar='REPORT')
    parser.add_argument('--candidate', nargs='+', required=True, type=Path, metavar='REPORT')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = compare_reports(args.baseline, args.candidate)
    encoded = json.dumps(result, ensure_ascii=False, indent=2) + '\n'
    if args.output:
        args.output.write_text(encoded, encoding='utf-8')
    else:
        print(encoded, end='')
    return {'passed': 0, 'failed': 1, 'rejected': 2}[result['status']]


if __name__ == '__main__':
    raise SystemExit(main())
