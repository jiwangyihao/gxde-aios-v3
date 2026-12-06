"""Private X11 fixtures: a no-focus EWMH dock and a real UTF-8 clipboard owner."""
import ctypes as C
from contextlib import contextmanager
import select
import threading


Display, Window, Atom = C.c_void_p, C.c_ulong, C.c_ulong


class _AnyEvent(C.Structure):
    _fields_ = [('type', C.c_int), ('serial', C.c_ulong), ('send_event', C.c_int),
                ('display', Display), ('window', Window)]


class _SelectionRequest(C.Structure):
    _fields_ = [('type', C.c_int), ('serial', C.c_ulong), ('send_event', C.c_int),
                ('display', Display), ('owner', Window), ('requestor', Window),
                ('selection', Atom), ('target', Atom), ('property', Atom), ('time', C.c_ulong)]


class _SelectionNotify(C.Structure):
    _fields_ = [('type', C.c_int), ('serial', C.c_ulong), ('send_event', C.c_int),
                ('display', Display), ('requestor', Window), ('selection', Atom),
                ('target', Atom), ('property', Atom), ('time', C.c_ulong)]


class _ConfigureEvent(C.Structure):
    _fields_ = _AnyEvent._fields_ + [('configured', Window), ('x', C.c_int), ('y', C.c_int),
                ('width', C.c_int), ('height', C.c_int), ('border_width', C.c_int),
                ('above', Window), ('override_redirect', C.c_int)]


class _Event(C.Union):
    _fields_ = [('type', C.c_int), ('any', _AnyEvent), ('request', _SelectionRequest),
                ('selection', _SelectionNotify), ('configure', _ConfigureEvent),
                ('pad', C.c_long * 24)]


class _WMHints(C.Structure):
    _fields_ = [('flags', C.c_long), ('input', C.c_int), ('initial_state', C.c_int),
                ('icon_pixmap', C.c_ulong), ('icon_window', Window), ('icon_x', C.c_int),
                ('icon_y', C.c_int), ('icon_mask', C.c_ulong), ('window_group', Window)]


X = C.CDLL('libX11.so.6')


def _bind(name, result, *args):
    fn = getattr(X, name)
    fn.restype, fn.argtypes = result, list(args)


_bind('XInitThreads', C.c_int)
assert X.XInitThreads(), 'The native clipboard fixture requires threaded Xlib'
_bind('XOpenDisplay', Display, C.c_char_p)
_bind('XCloseDisplay', C.c_int, Display)
_bind('XDefaultRootWindow', Window, Display)
_bind('XDefaultScreen', C.c_int, Display)
_bind('XDisplayWidth', C.c_int, Display, C.c_int)
_bind('XDisplayHeight', C.c_int, Display, C.c_int)
_bind('XConnectionNumber', C.c_int, Display)
_bind('XInternAtom', Atom, Display, C.c_char_p, C.c_int)
_bind('XCreateSimpleWindow', Window, Display, Window, C.c_int, C.c_int, C.c_uint,
      C.c_uint, C.c_uint, C.c_ulong, C.c_ulong)
_bind('XStoreName', C.c_int, Display, Window, C.c_char_p)
_bind('XSetWMHints', C.c_int, Display, Window, C.POINTER(_WMHints))
_bind('XChangeProperty', C.c_int, Display, Window, Atom, Atom, C.c_int, C.c_int,
      C.POINTER(C.c_ubyte), C.c_int)
_bind('XGetWindowProperty', C.c_int, Display, Window, Atom, C.c_long, C.c_long,
      C.c_int, Atom, C.POINTER(Atom), C.POINTER(C.c_int), C.POINTER(C.c_ulong),
      C.POINTER(C.c_ulong), C.POINTER(C.POINTER(C.c_ubyte)))
_bind('XFree', C.c_int, C.c_void_p)
_bind('XMapWindow', C.c_int, Display, Window)
_bind('XDestroyWindow', C.c_int, Display, Window)
_bind('XSelectInput', C.c_int, Display, Window, C.c_long)
_bind('XGetInputFocus', C.c_int, Display, C.POINTER(Window), C.POINTER(C.c_int))
_bind('XSetSelectionOwner', C.c_int, Display, Atom, Window, C.c_ulong)
_bind('XGetSelectionOwner', Window, Display, Atom)
_bind('XPending', C.c_int, Display)
_bind('XNextEvent', C.c_int, Display, C.POINTER(_Event))
_bind('XSendEvent', C.c_int, Display, Window, C.c_int, C.c_long, C.POINTER(_Event))
_bind('XFlush', C.c_int, Display)
_bind('XSync', C.c_int, Display, C.c_int)


class _Connection:
    def __init__(self):
        self.display = X.XOpenDisplay(None)
        assert self.display, 'Cannot connect the fixture to the private DISPLAY'
        self.root = X.XDefaultRootWindow(self.display)
        self.atoms = {}

    def atom(self, name):
        if name not in self.atoms:
            self.atoms[name] = X.XInternAtom(self.display, name.encode('ascii'), False)
        return self.atoms[name]

    def create_window(self):
        return X.XCreateSimpleWindow(self.display, self.root, 0, 0, 1, 1, 0, 0, 0)

    def set_cardinals(self, window, name, values, kind='CARDINAL'):
        data = (C.c_ulong * len(values))(*values)
        X.XChangeProperty(self.display, window, self.atom(name), self.atom(kind), 32, 0,
                          C.cast(data, C.POINTER(C.c_ubyte)), len(values))

    def cardinals(self, window, name):
        kind, size, count, remaining = Atom(), C.c_int(), C.c_ulong(), C.c_ulong()
        data = C.POINTER(C.c_ubyte)()
        status = X.XGetWindowProperty(self.display, window, self.atom(name), 0, 1024,
                                     False, 0, C.byref(kind), C.byref(size), C.byref(count),
                                     C.byref(remaining), C.byref(data))
        try:
            assert status == 0 and not remaining.value, 'Incomplete native property: ' + name
            if not kind.value:
                return []
            assert size.value == 32, 'Native property is not format 32: ' + name
            # Xlib expands each format-32 item to an unsigned long on this ABI.
            words = C.cast(data, C.POINTER(C.c_ulong))
            return [int(words[index]) for index in range(count.value)]
        finally:
            if data:
                X.XFree(data)

    def close(self):
        if self.display:
            X.XCloseDisplay(self.display)
            self.display = None


class NativeFixture(_Connection):
    """Publish reservations through Openbox, never by writing _NET_WORKAREA."""
    def __init__(self):
        super().__init__()
        screen = X.XDefaultScreen(self.display)
        self.screen = dict(x=0, y=0, width=X.XDisplayWidth(self.display, screen),
                           height=X.XDisplayHeight(self.display, screen))
        self.dock = None

    def workarea(self):
        desktop, = self.cardinals(self.root, '_NET_CURRENT_DESKTOP')
        areas = self.cardinals(self.root, '_NET_WORKAREA')
        rect = areas[desktop * 4:desktop * 4 + 4]
        assert len(rect) == 4, 'The private WM has not published its current work area'
        return dict(zip(('x', 'y', 'width', 'height'), rect))

    def focus(self):
        active = self.cardinals(self.root, '_NET_ACTIVE_WINDOW')
        focus, revert = Window(), C.c_int()
        X.XGetInputFocus(self.display, C.byref(focus), C.byref(revert))
        return dict(activeXid=str(active[0]) if active else None,
                    inputFocusXid=str(focus.value), revertTo=revert.value)

    def watch(self, window):
        # StructureNotify and FocusChange are observations, not focus setters.
        X.XSelectInput(self.display, int(window), (1 << 17) | (1 << 21))
        X.XSync(self.display, False)

    def events(self):
        names = {9: 'FocusIn', 10: 'FocusOut', 17: 'DestroyNotify', 18: 'UnmapNotify',
                 19: 'MapNotify', 21: 'ReparentNotify', 22: 'ConfigureNotify'}
        result = []
        while X.XPending(self.display):
            event = _Event()
            X.XNextEvent(self.display, C.byref(event))
            value = dict(type=names.get(event.type, str(event.type)),
                         xid=str(event.any.window), serial=int(event.any.serial),
                         synthetic=bool(event.any.send_event))
            if event.type == 22:
                value['rect'] = [event.configure.x, event.configure.y,
                                 event.configure.width, event.configure.height]
            result.append(value)
        return result

    def reserve(self, area):
        assert self.dock is None, 'Withdraw the preceding work-area fixture first'
        width, height = self.screen['width'], self.screen['height']
        x, y, w, h = (area[key] for key in ('x', 'y', 'width', 'height'))
        assert 0 < x and 0 < y and x + w < width and y + h < height
        self.dock = self.create_window()
        X.XStoreName(self.display, self.dock, b'Todo edit-frame workarea fixture')
        hints = _WMHints(flags=1, input=False)  # InputHint, without WM_TAKE_FOCUS.
        X.XSetWMHints(self.display, self.dock, C.byref(hints))
        self.set_cardinals(self.dock, '_NET_WM_WINDOW_TYPE', [self.atom('_NET_WM_WINDOW_TYPE_DOCK')], 'ATOM')
        self.set_cardinals(self.dock, '_NET_WM_DESKTOP', [0xffffffff])
        strut = [x, width - x - w, y, height - y - h]
        partial = [*strut, 0, height - 1, 0, height - 1, 0, width - 1, 0, width - 1]
        self.set_cardinals(self.dock, '_NET_WM_STRUT', strut)
        self.set_cardinals(self.dock, '_NET_WM_STRUT_PARTIAL', partial)
        X.XMapWindow(self.display, self.dock)
        X.XSync(self.display, False)
        return dict(xid=str(self.dock), requestedArea=area,
                    strutPartial=self.cardinals(self.dock, '_NET_WM_STRUT_PARTIAL'),
                    wmHints=self.cardinals(self.dock, 'WM_HINTS'),
                    windowType=self.cardinals(self.dock, '_NET_WM_WINDOW_TYPE'),
                    method='mapped InputHint=false dock; WM publishes _NET_WORKAREA')

    def withdraw(self):
        old = self.dock
        if old is not None:
            X.XDestroyWindow(self.display, old)
            self.dock = None
            X.XSync(self.display, False)
        return dict(dockXid=str(old) if old is not None else None, withdrawn=old is not None)

    def close(self):
        if self.display:
            self.withdraw()
            super().close()


class _Clipboard:
    def __init__(self, text):
        self.raw = text.encode('utf-8')
        self.ready, self.stopping = threading.Event(), threading.Event()
        self.failure, self.owner, self.requests = None, None, []
        self.thread = threading.Thread(target=self._serve, name='todo-frame-clipboard', daemon=True)

    def _serve(self):
        peer = None
        try:
            # A dedicated connection owns and serves the real X11 CLIPBOARD.
            peer = _Connection()
            self.owner = peer.create_window()  # Unmapped; cannot steal focus.
            selection = peer.atom('CLIPBOARD')
            targets = peer.atom('TARGETS')
            formats = {peer.atom(name): name for name in
                       ('UTF8_STRING', 'text/plain;charset=utf-8', 'text/plain', 'TEXT')}
            payload = C.create_string_buffer(self.raw)
            X.XSetSelectionOwner(peer.display, selection, self.owner, 0)
            X.XSync(peer.display, False)
            assert X.XGetSelectionOwner(peer.display, selection) == self.owner, 'Clipboard acquisition failed'
            self.ready.set()
            while not self.stopping.is_set():
                while X.XPending(peer.display):
                    event = _Event()
                    X.XNextEvent(peer.display, C.byref(event))
                    if event.type == 29:
                        raise AssertionError('Another client replaced the private clipboard during paste')
                    if event.type != 30:
                        continue
                    request = event.request
                    prop = request.property or request.target
                    accepted = request.selection == selection
                    if accepted and request.target == targets:
                        offered = (C.c_ulong * (len(formats) + 1))(targets, *formats)
                        X.XChangeProperty(peer.display, request.requestor, prop, peer.atom('ATOM'), 32, 0,
                                          C.cast(offered, C.POINTER(C.c_ubyte)), len(offered))
                        target_name = 'TARGETS'
                    elif accepted and request.target in formats:
                        X.XChangeProperty(peer.display, request.requestor, prop, request.target, 8, 0,
                                          C.cast(payload, C.POINTER(C.c_ubyte)), len(self.raw))
                        target_name = formats[request.target]
                    else:
                        accepted, target_name = False, str(request.target)
                    self.requests.append(dict(requestorXid=str(request.requestor), target=target_name,
                                              accepted=accepted, utf8Bytes=len(self.raw)
                                              if accepted and request.target in formats else 0))
                    reply = _Event()
                    reply.selection = _SelectionNotify(31, 0, True, peer.display, request.requestor,
                                                       request.selection, request.target,
                                                       prop if accepted else 0, request.time)
                    X.XSendEvent(peer.display, request.requestor, False, 0, C.byref(reply))
                    X.XFlush(peer.display)
                select.select([X.XConnectionNumber(peer.display)], [], [], .05)
        except Exception as error:
            self.failure = error
        finally:
            if peer is not None:
                peer.close()
            self.ready.set()

    def start(self):
        self.thread.start()
        assert self.ready.wait(5), 'The native clipboard owner did not become ready'
        if self.failure is not None:
            raise self.failure

    def close(self):
        self.stopping.set()
        self.thread.join(2)
        assert not self.thread.is_alive(), 'The native clipboard owner did not stop'
        if self.failure is not None:
            raise self.failure

    def observation(self):
        return dict(ownerXid=str(self.owner), offeredUtf8Hex=self.raw.hex(), requests=list(self.requests),
                    method='X11 SelectionRequest/SelectionNotify; physical Ctrl+V')


@contextmanager
def clipboard(text):
    owner = _Clipboard(text)
    try:
        owner.start()
        yield owner
    finally:
        owner.close()
