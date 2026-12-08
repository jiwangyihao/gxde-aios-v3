"""Measure application artwork separately from the desktop underneath the chat window."""
from collections import Counter
import os
from statistics import median

from PIL import ImageGrab
from attachments.verify import require
from genuine_shell_x11 import Background
from portal_popup_x11 import Native


def window_fields(native, xid, box, margins, visual):
    # Narrow interior strips in the two painted panes, outside controls, rounded corners and CSD.
    x, y, right, bottom = box
    left_pad, top_pad, right_pad, bottom_pad = margins
    cy = (y + top_pad + bottom - bottom_pad) // 2
    screen = ImageGrab.grab(xdisplay=os.environ['DISPLAY']).convert('RGB')
    result = {}
    for name, sx in [('sidebar', x + left_pad + 3), ('content', right - right_pad - 11)]:
        patch = (sx, cy, sx + 6, cy + 12)
        raw = native.image(xid, (sx-x, cy-y, 6, 12), visual)
        painted = [raw.rgba(u, v) for v in range(12) for u in range(6)]
        flat, count = Counter(painted).most_common(1)[0]
        require(count >= 60, f'Sampling rectangle {patch} is not on a flat {name} client field: {Counter(painted).most_common(4)}')
        # A compositor may dither the visible blur even when the client's field is uniform.
        channels = list(zip(*screen.crop(patch).getdata()))
        alpha = [rgba[3] for rgba in painted]
        result[name] = {'rect': patch, 'rgb': tuple(round(median(ch)) for ch in channels),
                        'screenRange': [(min(ch), max(ch)) for ch in channels], 'clientPixel': flat,
                        'alpha': [min(alpha), max(alpha)]}
    return result


def assert_material(fields, active):
    side, card = (fields[n]['alpha'] for n in ('sidebar', 'content'))
    if active:
        require(0 < side[0] <= side[1] < card[0] <= card[1] < 255,
                'Accepted backdrop lacks distinct translucent sidebar/content fields: '+str(fields))
    else:
        require(side == card == [255,255], 'Fallback is not fully opaque: '+str(fields))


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
    for item in pair: assert_material(item['fields'], False)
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
