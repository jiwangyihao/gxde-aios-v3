"""Measure application artwork separately from the desktop underneath the chat window."""
from collections import Counter
import os
from math import ceil, sqrt
from statistics import median

from PIL import Image, ImageDraw, ImageGrab
from attachments.verify import require
from genuine_shell_x11 import Background
from portal_popup_x11 import Native


def frame_alpha(alpha, frame, radius, scale):
    """Mask pixel centers using the native frame geometry, never the image's painted footprint."""
    def histogram(inset):
        x, y, w, h = (v * scale for v in frame)
        lo, hi = x + inset, x + w - inset
        top, bottom = y + inset, y + h - inset
        r = max(0, radius * scale - inset)
        mask = Image.new('1', alpha.size)
        pen = ImageDraw.Draw(mask)
        for row in range(ceil(top - .5), ceil(bottom - .5)):
            dy = max(0, top + r - (row + .5), (row + .5) - (bottom - r))
            cut = r - sqrt(max(0, r*r - dy*dy))
            pen.line((ceil(lo + cut - .5), row, ceil(hi - cut - .5) - 1, row), fill=1)
        return alpha.histogram(mask=mask)

    full = histogram(0)
    # The first mask includes the complete rounded client, including the T junction.
    # Additionally disallow even partial transparency away from the antialiased outermost edge.
    core = histogram(1)
    result = {'logicalFrame': list(frame), 'outerRadiusDIP': radius, 'scale': scale,
              'insidePixels': sum(full), 'alphaZeroInside': full[0], 'nonOpaqueCore': sum(core[:255])}
    require(result['insidePixels'] > 0 and not full[0] and not result['nonOpaqueCore'],
            'Transparent pixels inside the independently defined native frame: '+str(result))
    return result

def window_fields(native, xid, box, margins, visual):
    # This witness uses solid pictures; sample both ends of the titlebar fill away from controls.
    x, y, right, bottom = box
    left_pad, top_pad, right_pad, bottom_pad = margins
    cy = (y + top_pad + bottom - bottom_pad) // 2
    screen = ImageGrab.grab(xdisplay=os.environ['DISPLAY']).convert('RGB')
    result = {}
    for name, sx, sy in [('captionTop', x + left_pad + 70, y + top_pad + 3),
                         ('captionBottom', x + left_pad + 70, y + top_pad + 25),
                         ('sidebar', x + left_pad + 3, cy), ('content', right - right_pad - 11, y + top_pad + 102)]:
        patch = (sx, sy, sx + 6, sy + 12)
        raw = native.image(xid, (sx-x, sy-y, 6, 12), visual)
        painted = [raw.rgba(u, v) for v in range(12) for u in range(6)]
        flat, count = Counter(painted).most_common(1)[0]
        require(count >= 60, f'Sampling rectangle {patch} is not on a flat {name} client field: {Counter(painted).most_common(4)}')
        # A compositor may dither the visible blur even when the client's field is uniform.
        channels = list(zip(*screen.crop(patch).getdata()))
        alpha = [rgba[3] for rgba in painted]
        result[name] = {'rect': patch, 'rgb': tuple(round(median(ch)) for ch in channels),
                        'screenRange': [(min(ch), max(ch)) for ch in channels], 'clientPixel': flat,
                        'alpha': [min(alpha), max(alpha)]}
    for band in ('captionTop', 'captionBottom'):
        require(result[band]['clientPixel'] == result['sidebar']['clientPixel'],
                'Titlebar paint differs from the sidebar: '+str(result))
    return result


def assert_opaque_fields(fields):
    require(all(field['alpha'] == [255, 255] for field in fields.values()),
            'The app frame must back every interior field, independent of compositor support: '+str(fields))


def outside_pair(profile, box, fields, until):
    x, y, right, bottom = box
    def screen(): return ImageGrab.grab(xdisplay=os.environ['DISPLAY']).convert('RGB')
    width, height = screen().size
    outside = next((point for point in ((4,4),(width-5,4),(4,height-5),(width-5,height-5))
                    if not (x-2 <= point[0] <= right+2 and y-2 <= point[1] <= bottom+2)), None)
    require(outside is not None, 'No visible desktop pixel outside the chat window')
    n = Native(profile)
    try:
        bg = Background(n)
        try:
            pair = []
            for rgb in ((36,174,62),(200,38,167)):
                bg.set(rgb)
                until(lambda: screen().getpixel(outside)==rgb, 'The external desktop did not change color')
                pair.append({'outsidePoint':outside, 'outsideRgb':screen().getpixel(outside), 'fields':fields()})
        finally:
            bg.close()
    finally:
        n.close()
    for item in pair: assert_opaque_fields(item['fields'])
    for name in ('sidebar','content'):
        require(pair[0]['fields'][name]['rgb']==pair[1]['fields'][name]['rgb'],
                'External desktop color leaked through the '+name)
    return pair


def picture_mix(first, second, pictures):
    # Fraction of the user-selected picture's color change visible on each surface.
    delta = [b-a for a,b in zip(*pictures)]
    energy = sum(d*d for d in delta)
    fractions = {n:sum((b-a)*d for a,b,d in zip(first[n]['rgb'], second[n]['rgb'], delta))/energy
                 for n in ('sidebar','content')}
    require(0.02 < fractions['content'] < fractions['sidebar']-0.06 < 1.0,
            'User picture is absent or drawn with indistinguishable layer opacities: '+str(fractions))
    return fractions
