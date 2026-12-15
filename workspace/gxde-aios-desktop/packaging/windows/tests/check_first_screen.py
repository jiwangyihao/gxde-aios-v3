#!/usr/bin/env python3
"""Read first-screen QML content from a Win32 probe's client-area capture.

    python -B check_first_screen.py chat path/to/window.bmp

This checks pixels, not window ownership. Pair its receipt with the native
probe receipt from that run. Requires Pillow and Tesseract (eng + chi_sim).
No target binary, display, network, SDK or model is accessed by this reader.
"""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import unicodedata


# Two different pieces of visible product UI, not title-bar or window names.
# Each piece must be legible on one OCR line of the same client screenshot.
ANCHORS = {
    'chat': {
        'workspace': ('Chat / Code',),
        'empty conversation': ('How can I help', 'Start with a draft', '有什么可以帮你', '先写草稿'),
    },
    'portal': {
        'staging header or actions': ('暂存区', '内容工厂', 'Staging area', 'Content tools'),
        # Without a Host snapshot the real drop area shows its read-only state.
        'drop area': ('把内容放在这里', '拖入或粘贴', 'Drag or paste files',
                      '尚未取得暂存列表', 'No staging list received yet'),
    },
    'todo': {
        'new task or list': ('添加一件想做的事', '共享待办未就绪'),
        'offline service': ('等待待办主机', '连接待办主机后才能读取', 'DSH 未连接'),
    },
}


def normalized(text):
    return ''.join(c for c in unicodedata.normalize('NFKC', text).casefold() if c.isalnum())


def recognize(image, lang, psm):
    data = io.BytesIO()
    image.save(data, format='PNG')
    cmd = ['tesseract', 'stdin', 'stdout', '-l', lang, '--psm', str(psm), 'tsv']
    try:
        result = subprocess.run(cmd, input=data.getvalue(), capture_output=True, check=True, timeout=45)
    except subprocess.CalledProcessError as e:
        raise ValueError(e.stderr.decode(errors='replace').strip()) from e
    lines = {}
    for r in csv.DictReader(io.StringIO(result.stdout.decode('utf-8')), delimiter='\t', quoting=csv.QUOTE_NONE):
        if r['level'] != '5' or not r['text'].strip():
            continue
        key = tuple(r[k] for k in ('page_num', 'block_num', 'par_num', 'line_num'))
        words, boxes = lines.setdefault(key, ([], []))
        words.append(r['text'])
        x, y, w, h = (int(r[k]) for k in ('left', 'top', 'width', 'height'))
        boxes.append((x, y, x+w, y+h))
    return [(' '.join(words), [min(b[0] for b in boxes), min(b[1] for b in boxes),
                               max(b[2] for b in boxes), max(b[3] for b in boxes)])
            for words, boxes in lines.values()]


def check(intent, path):
    from PIL import Image
    raw = path.read_bytes()
    with Image.open(io.BytesIO(raw)) as image:
        width, height = image.size
        # Enlarge uniformly so that small native labels have enough pixels for OCR.
        scale = 2
        scaled = image.convert('RGB').resize((width*scale, height*scale), Image.Resampling.LANCZOS)
    expected = ANCHORS[intent]
    matches, attempts = {}, []
    for lang, psm in (('chi_sim+eng', 11), ('eng+chi_sim', 6)):
        lines = recognize(scaled, lang, psm)
        attempts.append({'language': lang, 'segmentation': psm,
                         'lines': [text for text, _ in lines]})
        for role, variants in expected.items():
            if role in matches:
                continue
            for text, box in lines:
                anchor = next((a for a in variants if normalized(a) in normalized(text)), None)
                if anchor:
                    matches[role] = {'matched': anchor, 'observedLine': text,
                                     'clientBox': [i / scale for i in box]}
                    break
        if len(matches) == len(expected):
            break
    missing = sorted(expected.keys() - matches.keys())
    return {'status': 'failed' if missing else 'passed', 'intent': intent,
            'clientPixels': [width, height], 'imageSha256': hashlib.sha256(raw).hexdigest(),
            'matches': matches, 'missing': missing, 'attempts': attempts}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('intent', choices=ANCHORS)
    p.add_argument('image', type=Path)
    args = p.parse_args()
    try:
        result = check(args.intent, args.image)
    except (OSError, ValueError, ImportError, subprocess.TimeoutExpired) as error:
        p.exit(2, f'First-screen OCR unavailable: {error}\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(result['status'] != 'passed')


if __name__ == '__main__':
    sys.exit(main())
