"""Offline semantic subject proposal and SAM refinement; no download or colour-key fallback."""
from hashlib import file_digest
from io import BytesIO
import json
from pathlib import Path

import numpy as np
import onnxruntime as ort
from PIL import Image, ImageChops, ImageOps


MAX_PIXELS = 16 * 1024 * 1024
HERE = Path(__file__).resolve().parent
LOCK = json.loads((HERE / 'background-lock.json').read_text(encoding='utf-8'))
MEAN = np.array((.485, .456, .406), dtype=np.float32)
STD = np.array((.229, .224, .225), dtype=np.float32)


def model_paths(*, verify=True):
    if (ort.__version__ not in LOCK['runtime']['versions']
            or 'CPUExecutionProvider' not in ort.get_available_providers()):
        raise ValueError('model-unavailable')
    paths = {}
    for role, asset in LOCK['assets'].items():
        path = HERE / 'rembg' / asset['name']
        if path.is_symlink() or not path.is_file() or path.stat().st_size != asset['bytes']:
            raise ValueError('model-unavailable')
        if verify:
            with path.open('rb') as source:
                if file_digest(source, 'sha256').hexdigest() != asset['sha256']:
                    raise ValueError('model-unavailable')
        paths[role] = path
    return paths


def capabilities(probe):
    try:
        model_paths(verify=probe)
    except (ValueError, OSError):
        return {}
    return {'remove_background': (20 << 20, remove_background)}


def _session(path):
    options = ort.SessionOptions()
    options.intra_op_num_threads = LOCK['runtime']['threads']
    options.inter_op_num_threads = 1
    options.add_session_config_entry('session.intra_op.allow_spinning', '0')
    # The encoder's large attention temporaries need not be retained for a
    # second image: every confirmed operation is its own short-lived process.
    options.enable_cpu_mem_arena = False
    options.enable_mem_pattern = False
    return ort.InferenceSession(str(path), sess_options=options,
                                providers=['CPUExecutionProvider'])


def _subject_box(rgb, path):
    pixels = np.asarray(rgb.resize((320, 320), Image.Resampling.LANCZOS), dtype=np.float32)
    pixels /= max(float(pixels.max()), 1.0)
    pixels -= MEAN
    pixels /= STD
    session = _session(path)
    prediction = session.run([session.get_outputs()[0].name],
        {session.get_inputs()[0].name: np.ascontiguousarray(pixels.transpose(2, 0, 1)[None])})[0][0, 0]
    low, high = float(prediction.min()), float(prediction.max())
    if not np.isfinite((low, high)).all() or high - low <= np.finfo(np.float32).eps:
        raise ValueError('no-subject')
    prediction -= low
    prediction /= high - low
    box = Image.fromarray((prediction > .5).astype(np.uint8)).getbbox()
    if box is None:
        raise ValueError('no-subject')
    return box


def _refine(rgb, box, paths):
    # These are the image canvas dimensions of rembg's pinned SAM export.
    scale = min(1024 / rgb.width, 684 / rgb.height)
    width, height = max(1, round(rgb.width * scale)), max(1, round(rgb.height * scale))
    canvas = Image.new('RGB', (1024, 684))
    canvas.paste(rgb.resize((width, height), Image.Resampling.BILINEAR))
    encoder = _session(paths['encoder'])
    embedding = encoder.run(None, {encoder.get_inputs()[0].name: np.asarray(canvas, dtype=np.float32)})[0]
    del encoder, canvas
    x0, y0, x1, y1 = box
    decoder = _session(paths['decoder'])
    masks, scores, _ = decoder.run(None, {
        'image_embeddings': embedding,
        'point_coords': np.array([[[x0 * width / 320, y0 * height / 320],
                                  [x1 * width / 320, y1 * height / 320], [0, 0]]], dtype=np.float32),
        'point_labels': np.array([[2, 3, -1]], dtype=np.float32),
        'mask_input': np.zeros((1, 1, 256, 256), dtype=np.float32),
        'has_mask_input': np.zeros(1, dtype=np.float32),
        'orig_im_size': np.array([684, 1024], dtype=np.float32),
    })
    # SAM logits express membership confidence, not optical alpha coverage.
    # Preserve weak foreground at the locked operating point; only resampling
    # determines edge coverage. This is never a colour-based correction.
    mask = (masks[0, int(scores[0].argmax())] > LOCK['maskLogitThreshold']).astype(np.uint8)
    mask *= 255
    return Image.fromarray(mask).crop((0, 0, width, height)).resize(rgb.size, Image.Resampling.LANCZOS)


def remove_background(data):
    try:
        source = Image.open(BytesIO(data), formats=('PNG', 'JPEG', 'WEBP', 'BMP'))
    except Image.DecompressionBombError as error:
        raise ValueError('limit') from error
    with source:
        if source.width * source.height > MAX_PIXELS or max(source.size) > 8192:
            raise ValueError('limit')
        if min(source.size) < 3 or getattr(source, 'is_animated', False):
            raise ValueError('unsupported-image')
        oriented = ImageOps.exif_transpose(source) if source.getexif().get(274) in range(2, 9) else source
        rgba = oriented.convert('RGBA')
    alpha = rgba.getchannel('A')
    if not alpha.getbbox():
        raise ValueError('no-subject')
    paths = model_paths()
    rgb = rgba.convert('RGB')
    box = _subject_box(rgb, paths['semantic'])
    mask = _refine(rgb, box, paths)
    rgba.putalpha(ImageChops.multiply(alpha, mask))
    if not rgba.getchannel('A').getbbox():
        raise ValueError('no-subject')
    rgba.info.clear()
    out = BytesIO()
    rgba.save(out, format='PNG')
    return out.getvalue()
