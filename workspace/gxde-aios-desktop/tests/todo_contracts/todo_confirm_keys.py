"""Targeted key-repeat witness for an isolated installed Todo Xvfb seat."""
import ctypes as C
import os
import re

from edit_frame_native import Display, X, _Connection, _Event


def set_seat_repeat():
    # The runner owns this Xvfb and its keyboard; never use the outer display.
    assert os.environ['F050_RUN'].startswith('/mnt/evidence/') and re.fullmatch(r':\d+(?:\.0)?', os.environ['DISPLAY'])
    X.XkbSetAutoRepeatRate.argtypes = [Display, C.c_uint, C.c_uint, C.c_uint]
    X.XkbGetAutoRepeatRate.argtypes = [Display, C.c_uint, C.POINTER(C.c_uint), C.POINTER(C.c_uint)]
    X.XAutoRepeatOn.argtypes = [Display]
    seat = _Connection()
    try:
        # Leave enough time to record the first frame before the X server repeats.
        assert X.XkbSetAutoRepeatRate(seat.display, 0x100, 1800, 50)
        X.XAutoRepeatOn(seat.display)
        X.XSync(seat.display, False)
        delay, interval = C.c_uint(), C.c_uint()
        assert X.XkbGetAutoRepeatRate(seat.display, 0x100, C.byref(delay), C.byref(interval))
        assert (delay.value, interval.value) == (1800, 50)
        return dict(delayMs=delay.value, intervalMs=interval.value, source='XkbGetAutoRepeatRate')
    finally:
        seat.close()


class _KeyEvent(C.Structure):
    _fields_ = [('type', C.c_int), ('serial', C.c_ulong), ('send_event', C.c_int),
                ('display', Display), ('window', C.c_ulong), ('root', C.c_ulong),
                ('subwindow', C.c_ulong), ('time', C.c_ulong), ('x', C.c_int),
                ('y', C.c_int), ('x_root', C.c_int), ('y_root', C.c_int),
                ('state', C.c_uint), ('keycode', C.c_uint), ('same_screen', C.c_int)]


class KeyTrace(_Connection):
    """Listen to real X key events; do not manufacture repeat with repeated commands."""
    def __init__(self, ui, key):
        super().__init__()
        X.XStringToKeysym.argtypes, X.XStringToKeysym.restype = [C.c_char_p], C.c_ulong
        X.XKeysymToKeycode.argtypes, X.XKeysymToKeycode.restype = [Display, C.c_ulong], C.c_ubyte
        X.XQueryKeymap.argtypes, X.XQueryKeymap.restype = [Display, C.POINTER(C.c_char)], C.c_int
        self.key, self.code = key, int(X.XKeysymToKeycode(self.display, X.XStringToKeysym(key.encode('ascii'))))
        assert self.code, 'No native keycode for ' + key
        self.watched, self.events = set(), []
        self.watch(ui.windows())

    def watch(self, windows):
        for xid in set(windows) - self.watched:
            X.XSelectInput(self.display, int(xid), 1 | 2)  # Nonexclusive KeyPress/KeyRelease observation.
            self.watched.add(xid)
        X.XSync(self.display, False)

    def read(self):
        while X.XPending(self.display):
            event = _Event()
            X.XNextEvent(self.display, C.byref(event))
            if event.type not in (2, 3):
                continue
            key = C.cast(C.byref(event), C.POINTER(_KeyEvent)).contents
            if key.keycode == self.code:
                self.events.append(dict(type='press' if key.type == 2 else 'release',
                                        xid=str(key.window), keycode=key.keycode, serverTime=int(key.time),
                                        sendEvent=bool(key.send_event)))
        keymap = C.create_string_buffer(32)
        X.XQueryKeymap(self.display, keymap)
        return dict(key=self.key, keycode=self.code, events=list(self.events),
                    nativePresses=sum(e['type'] == 'press' for e in self.events),
                    nativeReleases=sum(e['type'] == 'release' for e in self.events),
                    physicallyDown=bool(keymap.raw[self.code // 8] & (1 << (self.code % 8))),
                    watchedXids=sorted(self.watched))
