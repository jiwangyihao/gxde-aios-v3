"""Compare the installed speech dialog with the same Portal after dismissal."""
import json

from PIL import Image, ImageChops


def luminance(rgb):
    values = [v / 255 for v in rgb]
    return sum(k * (v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4)
               for k, v in zip((.2126, .7152, .0722), values))


def check_paint(root, scheme):
    def frame(phase):
        metadata = json.loads((root / (phase + "-ui.json")).read_bytes())
        with Image.open(root / (phase + ".png")) as image:
            return metadata, image.convert("RGB")

    def node(meta, names):
        result, = (n for n in meta["nodes"] if n["name"] in names)
        return result

    bare, reference = frame("title-dismissed")
    ox, oy, _, _ = bare["rect"]
    ex, ey, ew, eh = node(bare, {"Extract links and email addresses", "提取链接与邮箱"})["rect"]
    title_images, results = [], {}
    for phase in ("title-preview", "title-reading"):
        meta, image = frame(phase)
        if (meta["pid"], meta["window"], meta["rect"]) != (bare["pid"], bare["window"], bare["rect"]):
            raise ValueError("Portal moved or changed while measuring its header")
        dlg = node(meta, {"Local read-aloud", "本地朗读"})
        x, y, width, _ = dlg["rect"]
        voice, = (n for n in meta["nodes"] if "Flite" in n["name"] and n["rect"][0] >= x)
        left, bottom = voice["rect"][:2]
        split = x + width // 3
        # Exclude the title itself and the rounded border. The same screen coordinates
        # must contain real button glyphs once the popup has been dismissed.
        box = (max(split, ex + 8) - ox, max(y + 6, ey + 5) - oy,
               min(x + width - 12, ex + ew - 8) - ox, min(bottom - 5, ey + eh - 4) - oy)
        if box[2] <= box[0] or box[3] <= box[1]:
            raise ValueError("Missing header/underlying action overlap")
        old, covered = reference.crop(box), image.crop(box)
        dominant = lambda crop: max(crop.getcolors(crop.width * crop.height), key=lambda c: c[0])[1]
        bg, field = dominant(old), dominant(covered)
        ink = [(a, b) for b in range(old.height) for a in range(old.width)
               if max(abs(u-v) for u, v in zip(old.getpixel((a, b)), bg)) >= 80]
        if len(ink) < 25:
            raise ValueError("The underlying action supplied too few visible letter pixels")
        residual = sum(max(abs(u-v) for u, v in zip(covered.getpixel(pt), field)) > 3 for pt in ink)
        if residual:
            raise ValueError(f"{phase}: {residual}/{len(ink)} underlying glyph pixels show through the title")
        if (luminance(field) > .5) != (scheme == "light"):
            raise ValueError("The measured header did not use the selected theme")
        title = image.crop((left - ox - 2, y - oy + 6, split - ox, bottom - oy - 5))
        title_images.append(title)
        hist = title.getcolors(title.width * title.height)
        high_contrast = [(count, rgb) for count, rgb in hist
                         if (max(luminance(rgb), luminance(field)) + .05) /
                            (min(luminance(rgb), luminance(field)) + .05) >= 4.5]
        if sum(count for count, _ in high_contrast) < 30:
            raise ValueError("Header lost its own readable lettering")
        ink_box = ImageChops.difference(title, Image.new("RGB", title.size, field)).getbbox()
        if not ink_box or ink_box[0] <= 0 or ink_box[2] >= title.width or ink_box[3] >= title.height:
            raise ValueError("Title ink is clipped or crosses the comparison boundary")
        title.save(root / (phase + "-caption.png"))
        results[phase] = dict(name=dlg["name"], field=field, titleInkBox=ink_box,
                              highContrastTitlePixels=sum(c for c, _ in high_contrast),
                              overlapBox=box, underlyingGlyphPixels=len(ink), residualPixels=residual)
    if ImageChops.difference(*title_images).getbbox():
        raise ValueError("Starting speech changed the painted title")
    return results
