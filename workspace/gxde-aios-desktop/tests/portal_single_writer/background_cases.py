#!/usr/bin/python3
"""Original CC0 synthetic teddy-bear scenes; no external images or fonts."""
from io import BytesIO
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFilter


def scene(textured=True, touching=False, transparent=False):
    size = (640, 480)
    y, x = np.mgrid[:480, :640]
    if textured:
        rgb = np.stack((100 + 30*np.sin(x/13) + 20*np.cos(y/9),
                        140 + 35*np.sin((x+y)/19),
                        160 + 40*np.cos(x/11)*np.sin(y/17)), axis=2).astype('uint8')
        backdrop = Image.fromarray(rgb)
    else:
        backdrop = Image.new('RGB', size, (232, 223, 202))
    figure = Image.new('RGBA', size)
    mask = Image.new('L', size)
    draw, alpha = ImageDraw.Draw(figure), ImageDraw.Draw(mask)
    dx = -165 if touching else 0
    def ellipse(box, color):
        box = (box[0]+dx, box[1], box[2]+dx, box[3])
        draw.ellipse(box, fill=color)
        alpha.ellipse(box, fill=255)
    fur = (169, 103, 50, 255)
    dark = (111, 65, 31, 255)
    light = (205, 145, 79, 255)
    ellipse((177, 38, 267, 130), dark)
    ellipse((373, 38, 463, 130), dark)
    ellipse((188, 49, 256, 119), light)
    ellipse((384, 49, 452, 119), light)
    ellipse((154, 200, 263, 363), fur)
    ellipse((377, 200, 486, 363), fur)
    ellipse((210, 190, 430, 430), fur)
    ellipse((233, 224, 407, 400), (232, 223, 202, 255))
    ellipse((165, 357, 292, 456), dark)
    ellipse((348, 357, 475, 456), dark)
    ellipse((177, 368, 278, 445), light)
    ellipse((362, 368, 463, 445), light)
    ellipse((208, 57, 432, 260), fur)
    ellipse((250, 155, 390, 241), light)
    ellipse((258, 121, 282, 148), (20, 18, 17, 255))
    ellipse((358, 121, 382, 148), (20, 18, 17, 255))
    ellipse((263, 123, 270, 130), (255, 255, 255, 255))
    ellipse((363, 123, 370, 130), (255, 255, 255, 255))
    ellipse((301, 172, 339, 198), (32, 24, 20, 255))
    draw.line([(320+dx, 195), (320+dx, 214)], fill=(32, 24, 20, 255), width=3)
    draw.arc((290+dx, 190, 350+dx, 228), 5, 175, fill=(32, 24, 20, 255), width=3)
    if transparent:
        # Existing partial alpha and hidden RGB must not be made opaque again.
        original_alpha = np.asarray(mask).copy()
        original_alpha[:, 260:380] //= 2
        figure.putalpha(Image.fromarray(original_alpha))
        result = figure
    else:
        result = backdrop.convert('RGBA')
        result.alpha_composite(figure)
    return result, mask


def png(image):
    stream = BytesIO()
    image.save(stream, 'PNG')
    return stream.getvalue()


if __name__ == '__main__':
    import sys
    root = Path(sys.argv[1]); root.mkdir(parents=True, exist_ok=True)
    for name, options in [('texture', {}), ('touching', {'touching': True}),
                           ('same-colour', {'textured': False}), ('transparent', {'transparent': True})]:
        image, mask = scene(**options)
        (root / (name + '.png')).write_bytes(png(image))
        mask.save(root / (name + '-truth.png'))


def measure(original, truth, result):
    from PIL import ImageFilter
    source = np.asarray(original.convert('RGBA'))
    output = np.asarray(result.convert('RGBA'))
    expected = np.asarray(truth) / 255.0
    alpha = output[:, :, 3] / 255.0
    wanted = expected * source[:, :, 3] / 255.0
    foreground = expected > .5
    selected = alpha > .125
    intersection = np.count_nonzero(selected & foreground)
    union = np.count_nonzero(selected | foreground)
    inner = np.asarray(truth.filter(ImageFilter.MinFilter(9))) > 128
    outer = np.asarray(truth.filter(ImageFilter.MaxFilter(9))) < 128
    boundary = ~(inner | outer)
    return {'iou': float(intersection / max(union, 1)),
            'foregroundCoverage': float(alpha[inner].sum() / max(wanted[inner].sum(), 1)),
            'backgroundLeak': float(selected[outer].mean()),
            'boundaryMae': float(np.abs(alpha - wanted)[boundary].mean()),
            'softAlphaPixels': int(np.count_nonzero((output[:, :, 3] > 0) & (output[:, :, 3] < source[:, :, 3]))),
            'rgbUnchanged': bool(np.array_equal(source[:, :, :3], output[:, :, :3])),
            'alphaNeverIncreased': bool(np.all(output[:, :, 3] <= source[:, :, 3]))}


def require_quality(original, truth, result):
    properties = measure(original, truth, result)
    assert properties['iou'] > .93, properties
    assert properties['foregroundCoverage'] > .95, properties
    assert properties['backgroundLeak'] < .01, properties
    assert properties['boundaryMae'] < .30, properties
    assert properties['softAlphaPixels'] > 0, properties
    assert properties['rgbUnchanged'] and properties['alphaNeverIncreased'], properties
    return properties
