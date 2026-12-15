"""Remove an edge-connected, nearly uniform backdrop without changing the source."""
from io import BytesIO

from PIL import Image, ImageChops, ImageDraw, ImageOps, ImageStat


MAX_PIXELS = 16 * 1024 * 1024


def remove_background(data):
    with Image.open(BytesIO(data), formats=('PNG', 'JPEG', 'WEBP', 'BMP')) as source:
        width, height = source.size
        if (width * height > MAX_PIXELS or max(source.size) > 8192
                or min(source.size) < 3 or getattr(source, 'is_animated', False)):
            raise ValueError('unsupported-image')
        rgba = source.convert('RGBA')
        orientation = source.getexif().get(274)

    # Estimate the background from the entire perimeter, not just a corner.
    rgb = rgba.convert('RGB')
    border = Image.new('RGB', (2 * (width + height - 2), 1))
    border.paste(rgb.crop((0, 0, width, 1)))
    border.paste(rgb.crop((0, height - 1, width, height)), (width, 0))
    for offset, x in ((2 * width, 0), (2 * width + height - 2, width - 1)):
        edge = rgb.crop((x, 1, x + 1, height - 1)).transpose(Image.Transpose.TRANSPOSE)
        border.paste(edge, (offset, 0))
    color = tuple(ImageStat.Stat(border).median)

    def similar(image):
        delta = ImageChops.difference(image, Image.new('RGB', image.size, color))
        r, g, b = delta.split()
        return ImageChops.lighter(ImageChops.lighter(r, g), b).point([255] * 25 + [0] * 231)

    if similar(border).histogram()[255] * 2 <= border.width:
        raise ValueError('no-backdrop')
    # One padded component reaches all four edges, leaving enclosed regions intact.
    mask = ImageOps.expand(similar(rgb), border=1, fill=255)
    ImageDraw.floodfill(mask, (0, 0), 128)
    keep = mask.crop((1, 1, width + 1, height + 1)).point(lambda x: 0 if x == 128 else 255)
    alpha = rgba.getchannel('A')
    new_alpha = ImageChops.darker(alpha, keep)
    if not new_alpha.getbbox() or not ImageChops.difference(alpha, new_alpha).getbbox():
        raise ValueError('no-backdrop')
    rgba.putalpha(new_alpha)
    rgba.info.clear()
    if orientation in range(2, 9):
        rgba.getexif()[274] = orientation
        rgba.info['exif'] = rgba.getexif().tobytes()
    out = BytesIO()
    rgba.save(out, format='PNG')
    return out.getvalue()
