#!/usr/bin/env python3
"""Pixel evidence for an extraction dialog at two vertically shifted poses.

The caller supplies real RGB client captures and native-pixel AT-SPI rectangles.
No snapshot names, translated strings, or assumed screen coordinates are used.
All title/first-line pixels participate, including foreground glyphs. A single
narrow blinking caret may differ; pointers belong outside these interior strips.
"""

from contextlib import ExitStack
import json
from math import ceil

from PIL import Image, ImageStat


_RGB_TOLERANCE = 2
_BACKDROP_DELTA = 24
_MIN_CORE_PIXELS = 32
_MIN_CONTRAST = 4.5
_LINEAR = tuple(
    value / 3294.6 if value <= 10 else ((value / 255 + 0.055) / 1.055) ** 2.4
    for value in range(256)
)


def _require(condition, message):
    if not condition:
        raise AssertionError("result surface: " + message)


def _delta(a, b):
    """Largest RGB channel difference, in native 8-bit levels."""
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2]))


def _luminance(rgb):
    return 0.2126 * _LINEAR[rgb[0]] + 0.7152 * _LINEAR[rgb[1]] + 0.0722 * _LINEAR[rgb[2]]


def _rect(value, size, label):
    _require(len(value) == 4 and all(isinstance(n, int) for n in value),
             label + " must be an integer [x, y, width, height] rectangle at DPR=1")
    x, y, width, height = value
    _require(x >= 0 and y >= 0 and width > 0 and height > 0
             and x + width <= size[0] and y + height <= size[1],
             f"{label} {list(value)} is outside client {list(size)}")
    return tuple(value)


def _crop(image, rect):
    x, y, width, height = rect
    return image.crop((x, y, x + width, y + height))


def _texture(image):
    """Strong neighboring contrast, not just a different flat backdrop color."""
    grey = image.convert("L")
    pixels = grey.load()
    edges = bytearray(image.width * image.height)
    for y in range(1, image.height):
        for x in range(1, image.width):
            if (abs(pixels[x, y] - pixels[x - 1, y]) >= _BACKDROP_DELTA
                    or abs(pixels[x, y] - pixels[x, y - 1]) >= _BACKDROP_DELTA):
                edges[y * image.width + x] = 1
    return {"luma_range": list(grey.getextrema()), "edge_pixels": sum(edges)}, edges


def _foreground(image, scheme):
    """Find enough high-contrast ink to establish visible, correctly signed text."""
    area = image.width * image.height
    background_count, background = max(image.getcolors(area), key=lambda row: row[0])
    background_luminance = _luminance(background)
    cores = bytearray(area)
    left, top, right, bottom = image.width, image.height, -1, -1
    count = 0
    contrast_sum = 0.0
    rgb_sum = [0, 0, 0]
    for index, rgb in enumerate(image.getdata()):
        luminance = _luminance(rgb)
        # The signed ratio rejects light-on-light or dark-on-dark foreground.
        contrast = ((background_luminance + 0.05) / (luminance + 0.05)
                    if scheme == "light" else
                    (luminance + 0.05) / (background_luminance + 0.05))
        if contrast >= _MIN_CONTRAST:
            cores[index] = 1
            count += 1
            contrast_sum += contrast
            for channel in range(3):
                rgb_sum[channel] += rgb[channel]
            x, y = index % image.width, index // image.width
            left, top = min(left, x), min(top, y)
            right, bottom = max(right, x), max(bottom, y)
    return {
        "background_rgb": list(background),
        "background_luminance": round(background_luminance, 5),
        "background_mode_fraction": round(background_count / area, 5),
        "core_pixels": count,
        "core_bbox_in_strip": [left, top, right - left + 1, bottom - top + 1] if count else None,
        "core_mean_rgb": [round(value / count, 2) for value in rgb_sum] if count else None,
        "core_mean_contrast": round(contrast_sum / count, 3) if count else None,
    }, cores


def _compare_region(name, scheme, before, opened, failures):
    width, height = opened[0].size
    area = width * height
    textures, edge_masks = zip(*(_texture(image) for image in before))
    foregrounds, core_masks = zip(*(_foreground(image, scheme) for image in opened))
    changed_backdrop = changed_edges = challenged_cores = stable_cores = 0
    changed_output = changed_output_on_backdrop = 0
    total_delta = backdrop_output_delta = backdrop_input_delta = maximum_delta = 0
    significant_delta = significant_backdrop_delta = 0
    left, top, right, bottom = width, height, -1, -1
    for index, (b0, b1, o0, o1) in enumerate(zip(
            before[0].getdata(), before[1].getdata(),
            opened[0].getdata(), opened[1].getdata())):
        input_delta, output_delta = _delta(b0, b1), _delta(o0, o1)
        total_delta += output_delta
        maximum_delta = max(maximum_delta, output_delta)
        common_core = core_masks[0][index] and core_masks[1][index]
        if common_core and output_delta <= _RGB_TOLERANCE:
            stable_cores += 1
        if input_delta >= _BACKDROP_DELTA:
            changed_backdrop += 1
            changed_edges += bool(edge_masks[0][index] or edge_masks[1][index])
            challenged_cores += bool(common_core)
            backdrop_input_delta += input_delta
            backdrop_output_delta += output_delta
            if output_delta > _RGB_TOLERANCE:
                changed_output_on_backdrop += 1
                significant_backdrop_delta += output_delta
        if output_delta > _RGB_TOLERANCE:
            changed_output += 1
            significant_delta += output_delta
            x, y = index % width, index // width
            left, top = min(left, x), min(top, y)
            right, bottom = max(right, x), max(bottom, y)

    difference_box = [left, top, right - left + 1, bottom - top + 1] if changed_output else None
    # Do not erase the caret or any glyph footprint. Record the entire difference
    # and permit only one vertical <=2x26-pixel residual, never scattered ghosts.
    caret = (name == "first_line" and difference_box is not None
             and difference_box[2] <= 2 and difference_box[3] <= 26)
    pixel_limit = 52 if caret else 4
    mean_limit = 0.15
    # Discount only the observed caret residual, not its bounding rectangle or
    # a maximum-size allowance. Preserve the raw whole-strip metrics below.
    caret_pixels = changed_output if caret else 0
    caret_delta = significant_delta if caret else 0
    caret_backdrop_pixels = changed_output_on_backdrop if caret else 0
    caret_backdrop_delta = significant_backdrop_delta if caret else 0
    residual_mean = (total_delta - caret_delta) / (area - caret_pixels)
    remaining_backdrop = changed_backdrop - caret_backdrop_pixels
    backdrop_residual_mean = ((backdrop_output_delta - caret_backdrop_delta) / remaining_backdrop
                              if remaining_backdrop else None)
    minimum_backdrop = max(64, ceil(area * 0.01))
    result = {
        "size": [width, height],
        "pixels": area,
        "before": list(textures),
        "foreground": list(foregrounds),
        "backdrop_changed_pixels": changed_backdrop,
        "backdrop_changed_fraction": round(changed_backdrop / area, 5),
        "backdrop_changed_edge_pixels": changed_edges,
        "backdrop_changed_under_core_pixels": challenged_cores,
        "stable_core_pixels": stable_cores,
        "open_difference": {
            "above_tolerance_pixels": changed_output,
            "bbox_in_strip": difference_box,
            "max_channel_delta": maximum_delta,
            "mean_max_channel_delta": round(total_delta / area, 5),
            "caret_shaped": caret,
            "caret_discount_pixels": caret_pixels,
            "caret_discount_delta_sum": caret_delta,
            "residual_mean_max_channel_delta": round(residual_mean, 5),
            "allowed_pixels": pixel_limit,
            "allowed_mean_delta": round(mean_limit, 5),
        },
        "changed_backdrop_response": {
            "above_tolerance_pixels": changed_output_on_backdrop,
            "mean_max_channel_delta": round(backdrop_output_delta / changed_backdrop, 5)
            if changed_backdrop else None,
            "output_to_input_delta_ratio": round(backdrop_output_delta / backdrop_input_delta, 5)
            if backdrop_input_delta else None,
            "caret_discount_pixels": caret_backdrop_pixels,
            "caret_discount_delta_sum": caret_backdrop_delta,
            "residual_pixels": remaining_backdrop,
            "residual_mean_max_channel_delta": round(backdrop_residual_mean, 5)
            if backdrop_residual_mean is not None else None,
            "allowed_residual_mean_delta": mean_limit,
        },
        "minimum_changed_backdrop_pixels": minimum_backdrop,
    }
    if changed_backdrop < minimum_backdrop or changed_edges < 48:
        failures.append(
            f"{name}: insufficient backdrop challenge: {changed_backdrop} pixels changed by "
            f">={_BACKDROP_DELTA} (need {minimum_backdrop}), including {changed_edges} "
            "contrast-edge pixels (need 48); move the dialog over genuinely different backdrop text")
    if max(row["luma_range"][1] - row["luma_range"][0] for row in textures) < 48:
        failures.append(f"{name}: before captures have no >=48-level local contrast; opacity is unproven")
    for index, row in enumerate(foregrounds):
        luminance = row["background_luminance"]
        if not (luminance >= 0.65 if scheme == "light" else luminance <= 0.20):
            failures.append(f"{name} sample {index}: {scheme} background luminance {luminance} "
                            "must be >=0.65 for light or <=0.20 for dark")
        if row["background_mode_fraction"] < 0.5:
            failures.append(f"{name} sample {index}: no dominant flat fill "
                            f"(mode fraction {row['background_mode_fraction']}, need >=0.5)")
        box = row["core_bbox_in_strip"]
        if row["core_pixels"] < _MIN_CORE_PIXELS or box is None or box[2] < 24 or box[3] < 5:
            failures.append(f"{name} sample {index}: unreadable or missing foreground: "
                            f"{row['core_pixels']} correctly signed >=4.5:1 core pixels, bbox {box}; "
                            "need >=32 pixels spanning >=24x5")
    if stable_cores < _MIN_CORE_PIXELS:
        failures.append(f"{name}: only {stable_cores} stable high-contrast foreground pixels; need >=32")
    if changed_output > pixel_limit or residual_mean > mean_limit:
        failures.append(
            f"{name}: backdrop imprint or unstable foreground: {changed_output} pixels differ by "
            f">{_RGB_TOLERANCE} (limit {pixel_limit}), residual mean channel-max delta "
            f"{residual_mean:.5f} (limit {mean_limit:.5f}), difference bbox {difference_box}; "
            "only a single <=2x26 first-line caret may vary; park the pointer outside both strips")
    if backdrop_residual_mean is not None and backdrop_residual_mean > mean_limit:
        failures.append(
            f"{name}: changed-backdrop imprint: residual mean channel-max delta "
            f"{backdrop_residual_mean:.5f} (limit {mean_limit:.5f}) over {remaining_backdrop} "
            f"challenged pixels after discounting {caret_backdrop_pixels} observed caret pixels; "
            "unchanged strip pixels must not dilute a faint backdrop response")
    return result


def _corner_checks(frame, index, failures):
    """Distinguish cut-away corners from a square fill when locally observable.

    The outside pixel color comes from the open capture, so modal dimming needs
    no assumed alpha. A uniform before backdrop makes that outside color a valid
    reference for the corner. Low contrast is reported as unmeasurable, not round.
    """
    dx, dy, dw, _ = frame["dialog"]
    results = {}
    for side, corner_x, direction in (("top_left", dx, 1), ("top_right", dx + dw - 1, -1)):
        def patch_box(u0, u1, v0, v1):
            x = min(corner_x + direction * u0, corner_x + direction * (u1 - 1))
            return [x, dy + v0, u1 - u0, v1 - v0]

        boxes = {
            "outside": patch_box(-4, -1, 1, 4),
            "corner": patch_box(1, 3, 1, 3),
            "inside": patch_box(6, 9, 6, 9),
            "flat": patch_box(12, 16, 3, 7),
        }
        if frame["nativeSoftwareFrame"]:
            boxes["corner"] = patch_box(1, 2, 1, 2)
            boxes["edge"] = patch_box(12, 16, 1, 2)
        row = {"boxes": boxes}
        results[side] = row
        if any(x < 0 or y < 0 or x + w > frame["open"].width or y + h > frame["open"].height
               for x, y, w, h in boxes.values()):
            row.update(status="not_measurable", reason="corner references fall outside the client")
            continue
        colors = {}
        spreads = {}
        for name, box in boxes.items():
            patch = _crop(frame["open"], box)
            colors[name] = ImageStat.Stat(patch).median
            spreads[name] = max(hi - lo for lo, hi in patch.getextrema())
        before_outside = _crop(frame["before"], boxes["outside"])
        before_corner = _crop(frame["before"], boxes["corner"])
        before_uniformity = max(
            _delta(ImageStat.Stat(before_outside).median, ImageStat.Stat(before_corner).median),
            *(hi - lo for patch in (before_outside, before_corner) for lo, hi in patch.getextrema()),
        )
        separation = _delta(colors["outside"], colors["flat"])
        row.update(rgb=colors, backdrop_spread=before_uniformity, fill_separation=separation)
        if before_uniformity > 6 or spreads["outside"] > 6 or spreads["flat"] > 6 or separation < 12:
            row.update(status="not_measurable", reason="need uniform local backdrop/fill and >=12-level separation")
            continue
        corner_to_outside = _delta(colors["corner"], colors["outside"])
        corner_to_fill = _delta(colors["corner"], colors["flat"])
        inside_to_fill = _delta(colors["inside"], colors["flat"])
        tolerance = max(3, separation * 0.20)
        if frame["nativeSoftwareFrame"]:
            # In the opaque fallback the corner continues the outline, not the title fill.
            edge_delta = _delta(colors["corner"], colors["edge"])
            solid = edge_delta <= tolerance and inside_to_fill <= tolerance and corner_to_outside > tolerance
            row.update(status="passed" if solid else "failed", expected="opaque square native frame",
                       corner_to_border=edge_delta, inside_to_fill=inside_to_fill)
            if not solid:
                failures.append(f"sample {index} {side}: uncomposited result corner leaked the backdrop")
            continue
        rounded = (corner_to_outside <= tolerance and corner_to_fill >= separation * 0.65
                   and inside_to_fill <= tolerance)
        row.update(status="passed" if rounded else "failed", corner_to_outside=corner_to_outside,
                   corner_to_fill=corner_to_fill, inside_to_fill=inside_to_fill,
                   allowed_reference_delta=round(tolerance, 3))
        if not rounded:
            failures.append(f"sample {index} {side}: corner does not cut away to the backdrop: "
                            f"corner/outside {corner_to_outside}, corner/fill {corner_to_fill}, "
                            f"inside/fill {inside_to_fill}, fill separation {separation}")
    return results


def verify_surface(scheme, samples):
    """Return JSON-safe visual evidence, or raise AssertionError with diagnostics.

    ``samples`` contains exactly two dictionaries: ``before`` and ``open`` PNG
    paths, plus ``dialog`` and ``editor`` client-relative [x, y, width, height].
    Keep process/theme/content and width fixed; change client height to move the
    dialog. Capture after animations settle, with the pointer outside the dialog.
    """
    _require(scheme in ("light", "dark"), f"unsupported color scheme {scheme!r}")
    _require(len(samples) == 2, "exactly two before/open poses are required")
    failures = []
    report = {
        "scheme": scheme,
        "coordinate_space": "client native pixels, DPR=1; boxes are [x,y,width,height]",
        "limits": {
            "rgb_tolerance": _RGB_TOLERANCE,
            "backdrop_delta": _BACKDROP_DELTA,
            "minimum_changed_edge_pixels": 48,
            "minimum_core_pixels": _MIN_CORE_PIXELS,
            "minimum_core_contrast": _MIN_CONTRAST,
        },
        "samples": [],
        "regions": {},
    }
    with ExitStack() as stack:
        frames = []
        for index, sample in enumerate(samples):
            frame = {"nativeSoftwareFrame": sample.get("nativeSoftwareFrame", False)}
            for phase in ("before", "open"):
                image = stack.enter_context(Image.open(sample[phase]))
                _require(image.format == "PNG" and image.mode == "RGB",
                         f"sample {index} {phase} must be an RGB PNG, got {image.format}/{image.mode}")
                image.load()
                frame[phase] = image
            size = frame["open"].size
            _require(frame["before"].size == size,
                     f"sample {index}: before/open client sizes differ")
            for name in ("dialog", "editor"):
                frame[name] = _rect(sample[name], size, f"sample {index} {name}")
            dx, dy, dw, dh = frame["dialog"]
            ex, ey, ew, eh = frame["editor"]
            _require(ex >= dx + 8 and ex + ew <= dx + dw - 8
                     and ey >= dy + 25 and ey + eh <= dy + dh and ew >= 64 and eh >= 40,
                     f"sample {index}: editor {list(frame['editor'])} leaves no safe title/first-line "
                     f"strips inside dialog {list(frame['dialog'])}")
            # Title: full editor-aligned width, below the rounded top edge.
            # First line: include the left padding/caret and every glyph; omit
            # only the field border and right-hand scrollbar, never text masks.
            frame["strips"] = {
                "title": (ex, dy + 8, ew, ey - dy - 9),
                "first_line": (ex + 3, ey + 3, ew - 16, 30),
            }
            frames.append(frame)
            report["samples"].append({
                "client_size": list(size),
                "dialog": list(frame["dialog"]),
                "editor": list(frame["editor"]),
                "strips": {name: list(rect) for name, rect in frame["strips"].items()},
            })
        a, b = frames
        _require(a["open"].width == b["open"].width and a["open"].height != b["open"].height,
                 "poses must keep client width fixed and change client height")
        _require(a["dialog"][0] == b["dialog"][0] and a["dialog"][1] != b["dialog"][1]
                 and a["dialog"][2:] == b["dialog"][2:],
                 "poses must move the same-sized dialog vertically, without horizontal resizing/repositioning")
        relative_editors = [(f["editor"][0] - f["dialog"][0], f["editor"][1] - f["dialog"][1],
                             *f["editor"][2:]) for f in frames]
        _require(relative_editors[0] == relative_editors[1],
                 f"editor geometry changed relative to the dialog: {relative_editors}")
        for name in ("title", "first_line"):
            before = [_crop(frame["before"], frame["strips"][name]) for frame in frames]
            opened = [_crop(frame["open"], frame["strips"][name]) for frame in frames]
            report["regions"][name] = _compare_region(name, scheme, before, opened, failures)
        for index, frame in enumerate(frames):
            report["samples"][index]["corners"] = _corner_checks(frame, index, failures)
    report["status"] = "failed" if failures else "passed"
    report["failures"] = failures
    _require(not failures, json.dumps(report, sort_keys=True))
    return report
