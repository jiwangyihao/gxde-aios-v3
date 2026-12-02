"""Independent comparison with the system ICU C word-break API, not Node or a string splitter."""
import ctypes as c
import ctypes.util
import json
import re
import sys

name = ctypes.util.find_library('icui18n')
if not name:
    sys.exit('System ICU i18n library is unavailable')
lib = c.CDLL(name)
match = re.search(r'\.so\.(\d+)', name)

def bind(symbol, result, *args):
    fn = getattr(lib, symbol + '_' + match.group(1), None) if match else None
    if fn is None:
        fn = getattr(lib, symbol)
    fn.restype = result
    fn.argtypes = list(args)
    return fn

i32, ptr = c.c_int32, c.c_void_p
open_breaks = bind('ubrk_open', ptr, c.c_int, c.c_char_p, c.POINTER(c.c_uint16), i32, c.POINTER(i32))
first = bind('ubrk_first', i32, ptr)
advance = bind('ubrk_next', i32, ptr)
status = bind('ubrk_getRuleStatus', i32, ptr)
close = bind('ubrk_close', None, ptr)
version = (c.c_uint8 * 4)()
bind('u_getVersion', None, c.POINTER(c.c_uint8))(version)
encoding = 'utf-16-le' if sys.byteorder == 'little' else 'utf-16-be'

def segment(text):
    data = text.encode(encoding)
    length = len(data) // 2
    chars = (c.c_uint16 * (length + 1)).from_buffer_copy(data + b'\0\0')
    error = i32(0)
    iterator = open_breaks(1, b'zh', chars, length, c.byref(error))  # UBRK_WORD
    if error.value > 0 or not iterator:
        raise RuntimeError('Cannot obtain the Chinese ICU word breaker: ' + str(error.value))
    try:
        words = []
        start = first(iterator)
        while True:
            end = advance(iterator)
            if end == -1:  # UBRK_DONE
                return words
            if status(iterator) >= 100:  # UBRK_WORD_NONE_LIMIT
                words.append({'text': data[2*start:2*end].decode(encoding), 'start': start, 'end': end})
            start = end
    finally:
        close(iterator)

texts = json.load(sys.stdin)
json.dump({'library': name, 'version': list(version), 'locale': 'zh', 'breakType': 'UBRK_WORD',
           'words': {label: segment(text) for label, text in texts.items()}}, sys.stdout, ensure_ascii=True)
