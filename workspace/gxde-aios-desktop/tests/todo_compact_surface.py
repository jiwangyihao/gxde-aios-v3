"""Native-only Todo surface evidence on the runner's authenticated private Xvfb.

Call after Openbox AND the private session/accessibility buses are ready::

    compositor = start_compositor(stack, args.compositor)
    surface = measure_surface(app.pid, xid, args.scheme,
                              compositor['active'], artifacts, stage)

``stack`` is an ExitStack; the compositor is stopped before it unwinds. None
attests that _NET_WM_CM_S<n> has no owner, rather than disabling a foreign
compositor. A supplied binary must be the authenticated Ubuntu xcompmgr below;
run it with -n (client-side compositing, no shadows/fades). The launcher may
read-only bind the standalone executable to /mnt/xcompmgr. It needs the usual
/usr loader/libs, not a package installation or LD_LIBRARY_PATH.

Direct dependencies: Python standard library, libX11.so.6, libXrender.so.1,
and the existing attachments.desktop/verify helpers. The compositor additionally
links libXcomposite.so.1, libXdamage.so.1, libXfixes.so.3 and libXext.so.6.
DISPLAY, XAUTHORITY, GXDE_ATTACHMENT_XVFB_PID, DBUS_SESSION_BUS_ADDRESS and
AT_SPI_BUS_ADDRESS must pass the existing private-environment attestation.
HOME=M9_TEST_HOME, DSH_HOME=$M9_LANE/profile/dsh and all XDG directories belong
in the launcher's isolated profile. The caller supplies xvfb-run -a and
dbus-run-session; this module never opens a second display or touches Qt state.

Rects/extents are physical X pixels, not QML logical pixels. The background
patch is selected from flat side gutters, away from rounded corners and UI.
Opaque foreground samples are contrast-selected pixels, not semantic claims
about a particular AT-SPI control. No whole-desktop capture is saved: only the
Todo client plus a narrow synthetic underlay border, its backing pixels and
owned XRender pixmaps. Every invocation gets a new evidence directory, including
failures. Raw alpha AND server-rendered black/white blending are required when
a desktop capture cannot expose alpha; depth 32 alone is never evidence.
"""

from __future__ import annotations

from collections import Counter
from contextlib import ExitStack
import ctypes as C
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import time
import zlib

from attachments.desktop import _private_environment, _require
from attachments.verify import stop


# Ubuntu resolute, xcompmgr 1.1.8-1build1 amd64. InRelease -> Packages -> deb
# verification lives in the private lane's compositor/package-* evidence.
_XCOMPMGR_SHA256 = 'fc37649e20c92de35b6ae148cee6a8f33a1474a01609a9e1a8099bb22c94eb33'
_XCOMPMGR_PACKAGE_SHA256 = '94768628076cd3ceb21e350f10070cef9933d724b87e12ad16a7af4ebefabd3b'
_U = C.c_ulong
_I = C.c_int
_P = C.c_void_p


class _Attributes(C.Structure):
    _fields_ = [(name, _I) for name in ('x', 'y', 'width', 'height', 'border_width', 'depth')] + [
        ('visual', _P), ('root', _U), ('window_class', _I), ('bit_gravity', _I),
        ('win_gravity', _I), ('backing_store', _I), ('backing_planes', _U),
        ('backing_pixel', _U), ('save_under', _I), ('colormap', _U),
        ('map_installed', _I), ('map_state', _I), ('all_event_masks', C.c_long),
        ('your_event_mask', C.c_long), ('do_not_propagate_mask', C.c_long),
        ('override_redirect', _I), ('screen', _P)]


class _SetAttributes(C.Structure):
    _fields_ = [('background_pixmap', _U), ('background_pixel', _U),
                ('border_pixmap', _U), ('border_pixel', _U), ('bit_gravity', _I),
                ('win_gravity', _I), ('backing_store', _I), ('backing_planes', _U),
                ('backing_pixel', _U), ('save_under', _I), ('event_mask', C.c_long),
                ('do_not_propagate_mask', C.c_long), ('override_redirect', _I),
                ('colormap', _U), ('cursor', _U)]


class _Changes(C.Structure):
    _fields_ = [('x', _I), ('y', _I), ('width', _I), ('height', _I),
                ('border_width', _I), ('sibling', _U), ('stack_mode', _I)]


class _XImage(C.Structure):
    _fields_ = [('width', _I), ('height', _I), ('xoffset', _I), ('format', _I),
                ('data', _P), ('byte_order', _I), ('bitmap_unit', _I),
                ('bitmap_bit_order', _I), ('bitmap_pad', _I), ('depth', _I),
                ('bytes_per_line', _I), ('bits_per_pixel', _I), ('red_mask', _U),
                ('green_mask', _U), ('blue_mask', _U), ('obdata', _P),
                ('functions', _P * 6)]


class _DirectFormat(C.Structure):
    _fields_ = [(name, C.c_short) for name in
                ('red', 'redMask', 'green', 'greenMask', 'blue', 'blueMask', 'alpha', 'alphaMask')]


class _Format(C.Structure):
    _fields_ = [('id', _U), ('type', _I), ('depth', _I),
                ('direct', _DirectFormat), ('colormap', _U)]


class _Color(C.Structure):
    _fields_ = [(name, C.c_ushort) for name in ('red', 'green', 'blue', 'alpha')]


class _Error(C.Structure):
    _fields_ = [('type', _I), ('display', _P), ('resourceid', _U), ('serial', _U),
                ('error_code', C.c_ubyte), ('request_code', C.c_ubyte), ('minor_code', C.c_ubyte)]


_ErrorHandler = C.CFUNCTYPE(_I, _P, C.POINTER(_Error))


def _bind(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype, function.argtypes = result, arguments
    return function


def _format_info(pointer):
    _require(bool(pointer) and pointer.contents.type == 1, 'A direct XRender visual is required')
    value = pointer.contents
    return dict(id=hex(value.id), depth=value.depth,
                channels={name: [getattr(value.direct, name), getattr(value.direct, name + 'Mask')]
                          for name in ('red', 'green', 'blue', 'alpha')})


@dataclass
class _Image:
    width: int
    height: int
    stride: int
    depth: int
    byte_order: int
    data: bytes
    visual: dict

    def __post_init__(self):
        # Xvfb's depth-24/32 ZPixmap transport is 32 bits/pixel. Retain the exact
        # bytes (including scanline padding); view them without another copy.
        _require(self.byte_order == (0 if sys.byteorder == 'little' else 1),
                 'The private Xvfb must use the native pixel byte order')
        self.words = memoryview(self.data).cast('I')

    def rgba(self, x, y, *, straight=False):
        pixel = self.words[y * self.stride + x]
        channels = []
        for name in ('red', 'green', 'blue', 'alpha'):
            shift, mask = self.visual['channels'][name]
            channels.append(round(((pixel >> shift) & mask) * 255 / mask) if mask else
                            (255 if name == 'alpha' else 0))
        if straight and 0 < channels[3] < 255:
            channels[:3] = [min(255, round(channel * 255 / channels[3])) for channel in channels[:3]]
        return tuple(channels)

    def metadata(self):
        return dict(width=self.width, height=self.height, depth=self.depth,
                    bytesPerLine=self.stride * 4, bitsPerPixel=32, byteOrder=self.byte_order,
                    visual=self.visual, sha256=hashlib.sha256(self.data).hexdigest())


class _X11:
    def __init__(self):
        self.x = C.CDLL('libX11.so.6')
        self.render = C.CDLL('libXrender.so.1')
        ip, up = C.POINTER(_I), C.POINTER(_U)
        for name, result, arguments in (
            ('XOpenDisplay', _P, [C.c_char_p]), ('XCloseDisplay', _I, [_P]),
            ('XDefaultScreen', _I, [_P]), ('XRootWindow', _U, [_P, _I]),
            ('XDefaultVisual', _P, [_P, _I]), ('XDefaultDepth', _I, [_P, _I]),
            ('XInternAtom', _U, [_P, C.c_char_p, _I]),
            ('XGetSelectionOwner', _U, [_P, _U]), ('XGetAtomName', _P, [_P, _U]),
            ('XGetWindowAttributes', _I, [_P, _U, C.POINTER(_Attributes)]),
            ('XGetWindowProperty', _I, [_P, _U, _U, C.c_long, C.c_long, _I, _U,
                                      up, ip, up, up, C.POINTER(_P)]),
            ('XFree', _I, [_P]), ('XQueryTree', _I, [_P, _U, up, up, C.POINTER(up), C.POINTER(C.c_uint)]),
            ('XTranslateCoordinates', _I, [_P, _U, _U, _I, _I, ip, ip, up]),
            ('XQueryExtension', _I, [_P, C.c_char_p, ip, ip, ip]),
            ('XCreateWindow', _U, [_P, _U, _I, _I, C.c_uint, C.c_uint, C.c_uint,
                                  _I, C.c_uint, _P, _U, C.POINTER(_SetAttributes)]),
            ('XConfigureWindow', _I, [_P, _U, C.c_uint, C.POINTER(_Changes)]),
            ('XMapWindow', _I, [_P, _U]), ('XDestroyWindow', _I, [_P, _U]),
            ('XSetWindowBackground', _I, [_P, _U, _U]), ('XClearWindow', _I, [_P, _U]),
            ('XSync', _I, [_P, _I]), ('XSetErrorHandler', _P, [_P]),
            ('XGetImage', C.POINTER(_XImage), [_P, _U, _I, _I, C.c_uint, C.c_uint, _U, _I]),
            ('XDestroyImage', _I, [C.POINTER(_XImage)]),
            ('XCreatePixmap', _U, [_P, _U, C.c_uint, C.c_uint, C.c_uint]),
            ('XFreePixmap', _I, [_P, _U]),
        ):
            _bind(self.x, name, result, *arguments)
        for name, result, arguments in (
            ('XRenderFindVisualFormat', C.POINTER(_Format), [_P, _P]),
            ('XRenderCreatePicture', _U, [_P, _U, C.POINTER(_Format), _U, _P]),
            ('XRenderFreePicture', None, [_P, _U]),
            ('XRenderFillRectangle', None, [_P, _I, _U, C.POINTER(_Color), _I, _I, C.c_uint, C.c_uint]),
            ('XRenderComposite', None, [_P, _I, _U, _U, _U, _I, _I, _I, _I, _I, _I, C.c_uint, C.c_uint]),
        ):
            _bind(self.render, name, result, *arguments)
        self.display = self.x.XOpenDisplay(None)
        _require(bool(self.display), 'Cannot open the attested private X display')
        self.errors = []

        def on_error(display, event):
            error = event.contents
            self.errors.append(dict(code=error.error_code, request=error.request_code,
                                    minor=error.minor_code, resource=hex(error.resourceid)))
            return 0

        self.handler = _ErrorHandler(on_error)
        self.previous_handler = self.x.XSetErrorHandler(C.cast(self.handler, _P))
        self.screen = self.x.XDefaultScreen(self.display)
        self.root = self.x.XRootWindow(self.display, self.screen)
        self.root_format = self.render.XRenderFindVisualFormat(
            self.display, self.x.XDefaultVisual(self.display, self.screen))
        self.root_visual = _format_info(self.root_format)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        try:
            if exc_type is None:
                self.sync()
        finally:
            self.x.XCloseDisplay(self.display)
            self.x.XSetErrorHandler(self.previous_handler)

    def sync(self):
        self.x.XSync(self.display, 0)
        _require(not self.errors, f'Native X request failed: {self.errors}')

    def atom(self, name):
        return self.x.XInternAtom(self.display, name.encode('ascii'), 0)

    def property(self, window, name):
        actual, form, count, rest, data = _U(), _I(), _U(), _U(), _P()
        status = self.x.XGetWindowProperty(self.display, window, self.atom(name), 0, 4096,
                                         0, 0, C.byref(actual), C.byref(form), C.byref(count),
                                         C.byref(rest), C.byref(data))
        try:
            self.sync()
            _require(status == 0 and rest.value == 0, f'Cannot read complete native property {name}')
            if not actual.value:
                return None
            if form.value == 32:
                return list(C.cast(data, C.POINTER(_U))[:count.value])
            if form.value == 8:
                return C.string_at(data, count.value).decode('utf-8', 'replace').rstrip('\0')
            raise AssertionError(f'Unexpected native property format for {name}: {form.value}')
        finally:
            if data:
                self.x.XFree(data)

    def atoms(self, window, name):
        names = []
        for atom in self.property(window, name) or []:
            pointer = self.x.XGetAtomName(self.display, atom)
            _require(bool(pointer), f'Cannot resolve atom from {name}')
            try:
                names.append(C.string_at(pointer).decode('ascii'))
            finally:
                self.x.XFree(pointer)
        return names

    def owner(self):
        selection = f'_NET_WM_CM_S{self.screen}'
        return selection, self.x.XGetSelectionOwner(self.display, self.atom(selection))

    def attributes(self, window):
        value = _Attributes()
        status = self.x.XGetWindowAttributes(self.display, window, C.byref(value))
        self.sync()
        _require(status != 0, 'Cannot measure native window attributes')
        return value

    def rect(self, window):
        attributes = self.attributes(window)
        x, y, child = _I(), _I(), _U()
        ok = self.x.XTranslateCoordinates(self.display, window, self.root, 0, 0,
                                          C.byref(x), C.byref(y), C.byref(child))
        self.sync()
        _require(ok != 0, 'Native window is not on the current screen')
        return [x.value, y.value, attributes.width, attributes.height]

    def frame(self, window):
        while True:
            root, parent, children, count = _U(), _U(), C.POINTER(_U)(), C.c_uint()
            ok = self.x.XQueryTree(self.display, window, C.byref(root), C.byref(parent),
                                   C.byref(children), C.byref(count))
            if children:
                self.x.XFree(children)
            self.sync()
            _require(ok != 0 and parent.value != 0, 'Cannot identify the native WM frame')
            if parent.value == self.root:
                return window
            window = parent.value

    def wm(self):
        check = self.property(self.root, '_NET_SUPPORTING_WM_CHECK')
        _require(check and len(check) == 1 and check[0] != 0, 'A real window manager is required')
        _require(self.property(check[0], '_NET_SUPPORTING_WM_CHECK') == check,
                 'Window manager check window is not live')
        name = self.property(check[0], '_NET_WM_NAME') or self.property(check[0], 'WM_NAME')
        _require(bool(name), 'The native window manager has no identity')
        return dict(window=hex(check[0]), name=name)

    def image(self, drawable, rect, visual):
        x, y, width, height = rect
        pointer = self.x.XGetImage(self.display, drawable, x, y, width, height, _U(-1).value, 2)
        try:
            self.sync()
            _require(bool(pointer), 'XGetImage did not return real pixels')
            value = pointer.contents
            _require(value.bits_per_pixel == 32 and value.xoffset == 0 and value.bytes_per_line % 4 == 0,
                     'Expected the private Xvfb 32-bit ZPixmap transport')
            return _Image(width, height, value.bytes_per_line // 4, value.depth, value.byte_order,
                          C.string_at(value.data, value.bytes_per_line * height), visual)
        finally:
            if pointer:
                self.x.XDestroyImage(pointer)


def _json(path, value):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False)
        stream.write('\n')


def _png(path, image):
    def chunk(stream, name, data):
        stream.write(struct.pack('!I', len(data)) + name + data +
                     struct.pack('!I', zlib.crc32(name + data)))

    with path.open('xb') as stream:
        stream.write(b'\x89PNG\r\n\x1a\n')
        chunk(stream, b'IHDR', struct.pack('!2I5B', image.width, image.height, 8, 6, 0, 0, 0))
        compressor = zlib.compressobj()
        for y in range(image.height):
            row = bytearray(1 + image.width * 4)
            for x in range(image.width):
                row[1 + x * 4:5 + x * 4] = bytes(image.rgba(x, y, straight=True))
            compressed = compressor.compress(row)
            if compressed:
                chunk(stream, b'IDAT', compressed)
        chunk(stream, b'IDAT', compressor.flush())
        chunk(stream, b'IEND', b'')


def start_compositor(stack, executable: str | None):
    """Start verified xcompmgr on this X server, or attest its absence; return evidence."""
    _private_environment(Path(os.environ['M9_TEST_HOME']))
    with _X11() as x:
        wm = x.wm()
        selection, owner = x.owner()
        _require(owner == 0, 'Refusing to replace a compositor already on this private display')
        report = dict(active=False, selection=selection, owner=hex(owner), pid=None,
                      executable=None, sha256=None, display=os.environ['DISPLAY'], wm=wm)
        if executable is None:
            return report
        path = Path(executable).resolve(strict=True)
        _require(path.is_file() and os.access(path, os.X_OK), 'The supplied compositor must be executable')
        with path.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        _require(digest == _XCOMPMGR_SHA256, 'Supplied compositor differs from the authenticated xcompmgr')
        for extension in ('Composite', 'RENDER', 'DAMAGE', 'XFIXES'):
            opcode, event, error = _I(), _I(), _I()
            _require(x.x.XQueryExtension(x.display, extension.encode(), C.byref(opcode),
                                        C.byref(event), C.byref(error)) != 0,
                     f'The private X server lacks {extension}')
        # Inherit the runner's private log; no pipe can fill while the app runs.
        process = subprocess.Popen([str(path), '-n'], stdin=subprocess.DEVNULL)
        stack.callback(stop, process)
        deadline = time.monotonic() + 5
        while not owner:
            _require(process.poll() is None, 'Verified xcompmgr exited before owning the compositor selection')
            _require(time.monotonic() < deadline, 'Verified xcompmgr did not become ready')
            time.sleep(.04)
            _, owner = x.owner()
        time.sleep(.12)
        _require(process.poll() is None and x.owner()[1] == owner, 'Verified xcompmgr lost its selection')
        _require(Path('/proc', str(process.pid), 'exe').resolve() == path,
                 'The compositor process is not the supplied executable')
        report.update(active=True, owner=hex(owner), pid=process.pid, executable=str(path),
                      sha256=digest, packageSha256=_XCOMPMGR_PACKAGE_SHA256, arguments=['-n'])
        return report


def _native(x, window):
    attributes = x.attributes(window)
    frame = x.frame(window)
    resource = x.property(x.root, 'RESOURCE_MANAGER') or ''
    dpi = re.search(r'^Xft\.dpi:\s*([0-9.]+)', resource, re.M)
    native = dict(xid=hex(window), pid=x.property(window, '_NET_WM_PID'),
                  rect=x.rect(window), depth=attributes.depth, borderWidth=attributes.border_width,
                  frame=hex(frame), frameRect=x.rect(frame),
                  frameExtents=x.property(window, '_NET_FRAME_EXTENTS'),
                  types=x.atoms(window, '_NET_WM_WINDOW_TYPE'), states=x.atoms(window, '_NET_WM_STATE'),
                  motifHints=x.property(window, '_MOTIF_WM_HINTS'),
                  windowOpacity=x.property(window, '_NET_WM_WINDOW_OPACITY'),
                  overrideRedirect=bool(attributes.override_redirect), mapState=attributes.map_state,
                  wm=x.wm(), xftDpi=float(dpi[1]) if dpi else None)
    # Keep native observations available even when a contract assertion fails.
    return native, attributes, frame


def _assert_native(native, pid):
    _require(native['pid'] == [pid], 'The measured X window does not belong to the shipping app PID')
    _require(native['mapState'] == 2 and not native['overrideRedirect'],
             'Todo must be a viewable, WM-managed window')
    types = set(native['types'])
    # Qt's XCB backend adds this KDE type for FramelessWindowHint; it does not
    # imply the actual override_redirect attribute checked separately above.
    _require('_NET_WM_WINDOW_TYPE_NORMAL' in types and
             types <= {'_NET_WM_WINDOW_TYPE_NORMAL', '_KDE_NET_WM_WINDOW_TYPE_OVERRIDE'},
             'Todo must be an ordinary Qt.Window with only its optional KDE frameless companion')
    _require(native['frameExtents'] == [0, 0, 0, 0] and native['borderWidth'] == 0 and
             native['frameRect'] == native['rect'], 'Todo has an external WM frame or border')
    hints = native['motifHints']
    _require(hints and len(hints) >= 3 and hints[0] & 2 and hints[2] == 0,
             'Todo is missing its native frameless decoration hint')
    _require(native['windowOpacity'] in (None, [0xffffffff]),
             'Whole-window opacity would also make the content translucent')


def _settled_screen(x, rect):
    # Allow xcompmgr to consume damage, then require consecutive stable server
    # pixels. This is a bounded compositor-settling wait, not an assertion retry.
    time.sleep(.12)
    deadline = time.monotonic() + 2
    previous = x.image(x.root, rect, x.root_visual)
    while time.monotonic() < deadline:
        time.sleep(.06)
        current = x.image(x.root, rect, x.root_visual)
        if current.data == previous.data:
            return current
        previous = current
    raise AssertionError('The private surface did not settle for a native capture')


def _underlay_pair(x, frame, rect):
    left, top, width, height = rect
    screen = x.attributes(x.root)
    _require(0 <= left and 0 <= top and left + width <= screen.width and top + height <= screen.height,
             'The Todo surface must be entirely on the private screen')
    ux, uy = max(0, left - 4), max(0, top - 4)
    uw, uh = min(screen.width, left + width + 4) - ux, min(screen.height, top + height + 4) - uy
    dx, dy = left - ux, top - uy
    if dx:
        witness = [0, dy + height // 2]
    elif dy:
        witness = [dx + width // 2, 0]
    elif dx + width < uw:
        witness = [uw - 1, dy + height // 2]
    else:
        _require(dy + height < uh, 'No unobstructed synthetic underlay witness is available')
        witness = [dx + width // 2, uh - 1]
    attributes = _SetAttributes(background_pixel=0, override_redirect=1)
    underlay = x.x.XCreateWindow(x.display, x.root, ux, uy, uw, uh, 0, 0, 1, None,
                                (1 << 1) | (1 << 9), C.byref(attributes))
    try:
        x.x.XMapWindow(x.display, underlay)
        changes = _Changes(sibling=frame, stack_mode=1)  # Below, sharing the root parent.
        x.x.XConfigureWindow(x.display, underlay, (1 << 5) | (1 << 6), C.byref(changes))
        x.sync()
        black = _settled_screen(x, [ux, uy, uw, uh])
        white_pixel = sum(mask << shift for name, (shift, mask) in x.root_visual['channels'].items()
                          if name != 'alpha')
        x.x.XSetWindowBackground(x.display, underlay, white_pixel)
        x.x.XClearWindow(x.display, underlay)
        x.sync()
        white = _settled_screen(x, [ux, uy, uw, uh])
        observed = dict(rect=[ux, uy, uw, uh], clientOffset=[dx, dy], witness=witness,
                        black=list(black.rgba(*witness)), white=list(white.rgba(*witness)))
        observed['witnessPassed'] = max(observed['black'][:3]) <= 3 and min(observed['white'][:3]) >= 252
        return black, white, observed
    finally:
        x.x.XDestroyWindow(x.display, underlay)
        x.sync()


def _render_pair(x, drawable, source_format, width, height):
    # Read the REAL client drawable, not a reconstructed rectangle. Openbox may
    # redirect its frame rather than the client; naming a client pixmap is not
    # valid in that case. Render accepts the actual window as a source directly.
    with ExitStack() as resources:
        source = x.render.XRenderCreatePicture(x.display, drawable, source_format, 0, None)
        resources.callback(x.render.XRenderFreePicture, x.display, source)
        destination = x.x.XCreatePixmap(x.display, x.root, width, height,
                                        x.x.XDefaultDepth(x.display, x.screen))
        resources.callback(x.x.XFreePixmap, x.display, destination)
        picture = x.render.XRenderCreatePicture(x.display, destination, x.root_format, 0, None)
        resources.callback(x.render.XRenderFreePicture, x.display, picture)
        images = []
        for value in (0, 65535):
            color = _Color(value, value, value, 65535)
            x.render.XRenderFillRectangle(x.display, 1, picture, C.byref(color), 0, 0, width, height)
            x.render.XRenderComposite(x.display, 3, source, 0, picture, 0, 0, 0, 0, 0, 0, width, height)
            x.sync()
            images.append(x.image(destination, [0, 0, width, height], x.root_visual))
        return images


def _background_patch(raw, scale):
    size, inset = max(3, round(3 * scale)), max(3, round(4 * scale))
    top, bottom = round(18 * scale), raw.height - round(16 * scale) - size
    patches = []
    for side, left in (('left', inset), ('right', raw.width - inset - size)):
        for y in range(top, bottom + 1, size):
            pixel = raw.words[y * raw.stride + left]
            if all(raw.words[yy * raw.stride + xx] == pixel
                   for yy in range(y, y + size) for xx in range(left, left + size)):
                patches.append((pixel, left, y, side))
    _require(bool(patches), 'No unobstructed flat panel gutter can be measured')
    dominant, count = Counter(patch[0] for patch in patches).most_common(1)[0]
    matches = [patch for patch in patches if patch[0] == dominant]
    _require(count >= 4 and {patch[3] for patch in matches} == {'left', 'right'},
             'Background evidence needs the same flat panel color in both side gutters')
    _, left, top, _ = min(matches, key=lambda patch: abs(patch[2] - raw.height / 2))
    return dict(rect=[left, top, size, size], matchingPatches=count,
                rawRgba=list(raw.rgba(left, top)), straightRgba=list(raw.rgba(left, top, straight=True)),
                gutterPatches=[[patch[1], patch[2], size, size] for patch in matches])


def _pair_proof(raw, black, white, patch, offset=(0, 0)):
    left, top, width, height = patch
    deltas, black_errors, white_errors, alphas = [], [], [], []
    pixels = []
    for y in range(top, top + height):
        for px in range(left, left + width):
            source = raw.rgba(px, y)
            b, w = black.rgba(px + offset[0], y + offset[1]), white.rgba(px + offset[0], y + offset[1])
            deltas.extend(w[channel] - b[channel] for channel in range(3))
            black_errors.extend(abs(b[channel] - source[channel]) for channel in range(3))
            white_errors.extend(abs(w[channel] - min(255, source[channel] + 255 - source[3])) for channel in range(3))
            alphas.append(source[3])
            pixels.append(dict(x=px, y=y, raw=list(source), black=list(b), white=list(w)))
    delta = sum(deltas) / len(deltas)
    return dict(meanDelta=delta, deltaRange=[min(deltas), max(deltas)],
                observedAlpha=1 - delta / 255, rawAlphaRange=[min(alphas), max(alphas)],
                maxBlackError=max(black_errors), maxWhiteError=max(white_errors), pixels=pixels)


def _opaque_foreground(raw, black, white, background, scale, offset=(0, 0)):
    inset = max(3, round(10 * scale))
    samples, candidates = [], 0
    color = background['straightRgba'][:3]
    for y in range(inset, raw.height - inset):
        for px in range(inset, raw.width - inset):
            value = raw.rgba(px, y, straight=True)
            if value[3] < 253 or max(abs(value[channel] - color[channel]) for channel in range(3)) < 45:
                continue
            candidates += 1
            b, w = black.rgba(px + offset[0], y + offset[1]), white.rgba(px + offset[0], y + offset[1])
            if max(abs(w[channel] - b[channel]) for channel in range(3)) <= 3 and \
                    max(abs(b[channel] - value[channel]) for channel in range(3)) <= 4:
                samples.append(dict(x=px, y=y, rawStraight=list(value), black=list(b), white=list(w)))
                if len(samples) == 32:
                    return dict(passed=True, candidatesExamined=candidates, samples=samples,
                                selection='interior high-contrast foreground; not a semantic control locator')
    return dict(passed=len(samples) >= 8, candidatesExamined=candidates, samples=samples,
                selection='interior high-contrast foreground; not a semantic control locator')


def measure_surface(pid: int, xid: str, scheme: str, composited: bool, out: Path, stage: str) -> dict:
    """Assert native framing, palette and real alpha/opaque fallback; retain all evidence."""
    _require(scheme in ('light', 'dark'), 'Surface scheme must be light or dark')
    out = Path(out).resolve(strict=True)
    _private_environment(out)
    slug = re.sub(r'[^A-Za-z0-9_.-]+', '-', stage).strip('.-')[:64] or 'surface'
    directory = Path(tempfile.mkdtemp(prefix=f'surface-{slug}-{scheme}-', dir=out))
    directory.chmod(0o700)
    result = dict(passed=False, stage=stage, scheme=scheme, composited=composited,
                  artifacts=dict(directory=str(directory), result=str(directory / 'result.json')))
    try:
        window = int(xid, 16) if xid.lower().startswith('0x') else int(xid, 10)
        with _X11() as x:
            selection, owner = x.owner()
            result['compositor'] = dict(selection=selection, owner=hex(owner))
            _require(bool(owner) == composited, 'Actual compositor ownership differs from this test mode')
            native, attributes, frame = _native(x, window)
            result['native'] = native
            _json(directory / 'native.json', native)
            _assert_native(native, pid)
            scale = native['xftDpi'] / 96 if native['xftDpi'] else 1
            source_format = x.render.XRenderFindVisualFormat(x.display, attributes.visual)
            visual = _format_info(source_format)
            if composited:
                _require(visual['channels']['alpha'][1] != 0, 'Composited Todo has no real visual alpha channel')
            width, height = native['rect'][2:]
            raw = x.image(window, [0, 0, width, height], visual)
            (directory / 'client.ximage').write_bytes(raw.data)
            _json(directory / 'client-ximage.json', raw.metadata())
            _png(directory / 'client-alpha.png', raw)
            rendered_black, rendered_white = _render_pair(x, window, source_format, width, height)
            _png(directory / 'render-black.png', rendered_black)
            _png(directory / 'render-white.png', rendered_white)
            desktop_black, desktop_white, underlay = _underlay_pair(x, frame, native['rect'])
            _png(directory / 'desktop-black.png', desktop_black)
            _png(directory / 'desktop-white.png', desktop_white)
            result['artifacts'].update({name: str(directory / name) for name in (
                'native.json', 'client.ximage', 'client-ximage.json', 'client-alpha.png',
                'render-black.png', 'render-white.png', 'desktop-black.png', 'desktop-white.png')})
            background = _background_patch(raw, scale)
            rendered = _pair_proof(raw, rendered_black, rendered_white, background['rect'])
            desktop = _pair_proof(raw, desktop_black, desktop_white, background['rect'], underlay['clientOffset'])
            desktop['underlay'] = underlay
            desktop['passed'] = underlay['witnessPassed'] and desktop['maxBlackError'] <= 4 and desktop['maxWhiteError'] <= 4
            method = 'desktop-black-white' if desktop['passed'] else 'raw-alpha-and-server-xrender'
            foreground = _opaque_foreground(raw, rendered_black, rendered_white, background, scale)
            if desktop['passed']:
                foreground['desktop'] = _opaque_foreground(raw, desktop_black, desktop_white, background,
                                                           scale, underlay['clientOffset'])
            rgb = background['straightRgba'][:3]
            luminance = sum(channel * weight for channel, weight in zip(rgb, (.2126, .7152, .0722)))
            palette = dict(requested=scheme, measuredRgb=rgb, luminance=luminance,
                           passed=(luminance > 128 if scheme == 'light' else luminance < 128),
                           criterion='unpremultiplied panel luminance is on the requested side of 128')
            proof = dict(method=method, background=background, palette=palette, rawRender=rendered,
                         desktopPair=desktop, opaqueControls=foreground, expectedAlpha=.86 if composited else 1.0)
            result['proof'] = proof
            _json(directory / 'proof.json', proof)
            result['artifacts']['proof.json'] = str(directory / 'proof.json')
            _require(palette['passed'], f'Todo does not show the selected {scheme} panel palette')
            _require(rendered['maxBlackError'] <= 2 and rendered['maxWhiteError'] <= 2,
                     'Real XRender blending disagrees with the captured client alpha')
            if composited:
                _require(all(abs(alpha / 255 - .86) <= .02 for alpha in rendered['rawAlphaRange']) and
                         abs(rendered['observedAlpha'] - .86) <= .02,
                         'The panel background does not have the requested .86 alpha')
            else:
                _require(desktop['passed'] and max(abs(delta) for delta in desktop['deltaRange']) <= 2 and
                         rendered['rawAlphaRange'] == [255, 255],
                         'The non-composited panel is not an opaque fallback over real underlays')
            _require(foreground['passed'] and
                     ('desktop' not in foreground or foreground['desktop']['passed']),
                     'No separate opaque high-contrast foreground proof; opacity may affect all content')
            _require(x.owner()[1] == owner, 'Compositor ownership changed during the measurement')
            _require(x.rect(window) == native['rect'], 'The native Todo geometry changed during surface capture')
            result['passed'] = True
        return result
    except Exception as error:
        result['failure'] = f'{type(error).__name__}: {error}'
        raise
    finally:
        _json(directory / 'result.json', result)
