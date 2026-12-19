"""Windows registered hotkeys with a message pump independent of Tk's loop."""
import ctypes
from ctypes import wintypes
import string
import sys
import threading

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
ALL_MODIFIERS = MOD_ALT | MOD_CONTROL | MOD_SHIFT | MOD_WIN

PRIMARY_ID = 0x5343
BACKUP_ID = 0x5344

KEY_LABELS = {}
KEY_CODES = {}
_FUNCTION_KEYS = set()


def _register_key(label, code, function_key=False):
    KEY_LABELS[code] = label
    KEY_CODES[label.lower()] = code
    if function_key:
        _FUNCTION_KEYS.add(code)


for _number in range(1, 25):
    _register_key(f'F{_number}', 0x70 + _number - 1, function_key=True)
for _letter in string.ascii_uppercase:
    _register_key(_letter, ord(_letter))
for _digit in string.digits:
    _register_key(_digit, ord(_digit))
for _number in range(10):
    _register_key(f'Num{_number}', 0x60 + _number)
for _label, _code in [
    ('Space', 0x20), ('Tab', 0x09), ('Enter', 0x0D), ('Backspace', 0x08),
    ('Insert', 0x2D), ('Delete', 0x2E), ('Home', 0x24), ('End', 0x23),
    ('PageUp', 0x21), ('PageDown', 0x22), ('Up', 0x26), ('Down', 0x28),
    ('Left', 0x25), ('Right', 0x27), ('Pause', 0x13), ('PrintScreen', 0x2C),
    ('ScrollLock', 0x91), ('NumLock', 0x90), ('Num+', 0x6B), ('Num-', 0x6D),
    ('Num*', 0x6A), ('Num/', 0x6F), ('Num.', 0x6E), (';', 0xBA), ('=', 0xBB),
    (',', 0xBC), ('-', 0xBD), ('.', 0xBE), ('/', 0xBF), ('`', 0xC0),
    ('[', 0xDB), ('\\', 0xDC), (']', 0xDD), ("'", 0xDE),
]:
    _register_key(_label, _code)

_TK_KEYSYMS = {
    'space': 0x20, 'Return': 0x0D, 'KP_Enter': 0x0D, 'Tab': 0x09,
    'BackSpace': 0x08, 'Insert': 0x2D, 'Delete': 0x2E, 'Home': 0x24,
    'End': 0x23, 'Prior': 0x21, 'Next': 0x22, 'Up': 0x26, 'Down': 0x28,
    'Left': 0x25, 'Right': 0x27, 'Pause': 0x13, 'Print': 0x2C,
    'Scroll_Lock': 0x91, 'Num_Lock': 0x90, 'KP_Add': 0x6B,
    'KP_Subtract': 0x6D, 'KP_Multiply': 0x6A, 'KP_Divide': 0x6F,
    'KP_Decimal': 0x6E, 'semicolon': 0xBA, 'colon': 0xBA, 'equal': 0xBB,
    'plus': 0xBB, 'comma': 0xBC, 'less': 0xBC, 'minus': 0xBD,
    'underscore': 0xBD, 'period': 0xBE, 'greater': 0xBE, 'slash': 0xBF,
    'question': 0xBF, 'grave': 0xC0, 'asciitilde': 0xC0,
    'bracketleft': 0xDB, 'braceleft': 0xDB, 'backslash': 0xDC, 'bar': 0xDC,
    'bracketright': 0xDD, 'braceright': 0xDD, 'apostrophe': 0xDE,
    'quotedbl': 0xDE,
}
for _number in range(10):
    _TK_KEYSYMS[f'KP_{_number}'] = 0x60 + _number

_MODIFIER_KEYSYMS = {
    'Shift_L', 'Shift_R', 'Control_L', 'Control_R', 'Alt_L', 'Alt_R',
    'Meta_L', 'Meta_R', 'Win_L', 'Win_R', 'Super_L', 'Super_R',
}

DEFAULT_HOTKEY = {'modifiers': 0, 'key': 0x77, 'label': 'F8'}
BACKUP_HOTKEY = {'modifiers': MOD_CONTROL | MOD_SHIFT, 'key': 0x77, 'label': 'Ctrl+Shift+F8'}


def format_hotkey(modifiers, key):
    parts = []
    for flag, name in ((MOD_CONTROL, 'Ctrl'), (MOD_SHIFT, 'Shift'),
                       (MOD_ALT, 'Alt'), (MOD_WIN, 'Win')):
        if modifiers & flag:
            parts.append(name)
    parts.append(KEY_LABELS[key])
    return '+'.join(parts)


def normalize_hotkey(value):
    if not isinstance(value, dict):
        return None
    modifiers, key = value.get('modifiers'), value.get('key')
    if (not isinstance(modifiers, int) or isinstance(modifiers, bool)
            or not isinstance(key, int) or isinstance(key, bool)):
        return None
    modifiers &= ALL_MODIFIERS
    if key not in KEY_LABELS:
        return None
    if key not in _FUNCTION_KEYS and modifiers == 0:
        return None
    return {'modifiers': modifiers, 'key': key, 'label': format_hotkey(modifiers, key)}


def bindings_for(hotkey):
    primary = normalize_hotkey(hotkey) or DEFAULT_HOTKEY
    bindings = [(PRIMARY_ID, MOD_NOREPEAT | primary['modifiers'], primary['key'], primary['label'])]
    if (primary['modifiers'], primary['key']) != (BACKUP_HOTKEY['modifiers'], BACKUP_HOTKEY['key']):
        bindings.append((BACKUP_ID, MOD_NOREPEAT | BACKUP_HOTKEY['modifiers'],
                         BACKUP_HOTKEY['key'], BACKUP_HOTKEY['label']))
    return bindings


def _async_modifiers():
    if sys.platform != 'win32':
        return 0
    user32 = ctypes.windll.user32
    modifiers = 0
    if user32.GetAsyncKeyState(0x11) & 0x8000:
        modifiers |= MOD_CONTROL
    if user32.GetAsyncKeyState(0x10) & 0x8000:
        modifiers |= MOD_SHIFT
    if user32.GetAsyncKeyState(0x12) & 0x8000:
        modifiers |= MOD_ALT
    if (user32.GetAsyncKeyState(0x5B) | user32.GetAsyncKeyState(0x5C)) & 0x8000:
        modifiers |= MOD_WIN
    return modifiers


def modifiers_from_event(event):
    state = getattr(event, 'state', 0)
    modifiers = _async_modifiers()
    if state & 0x0004:
        modifiers |= MOD_CONTROL
    if state & 0x0001:
        modifiers |= MOD_SHIFT
    if state & (0x0008 | 0x20000):
        modifiers |= MOD_ALT
    return modifiers


def hotkey_from_event(event):
    """Convert a Tk key event to a persistent hotkey dictionary."""
    keysym = getattr(event, 'keysym', '')
    if keysym in _MODIFIER_KEYSYMS:
        return None
    keycode = getattr(event, 'keycode', 0)
    key = keycode if keycode in KEY_LABELS else _TK_KEYSYMS.get(keysym)
    if key is None and len(keysym) == 1 and keysym.isalnum():
        key = KEY_CODES.get(keysym.upper())
    if key not in KEY_LABELS:
        raise ValueError('不支持这个按键，请换一个组合键。')
    modifiers = modifiers_from_event(event)
    if key not in _FUNCTION_KEYS and modifiers == 0:
        raise ValueError('字母、数字和其他按键需要搭配 Ctrl、Shift、Alt 或 Win；F1–F24 可单独使用。')
    return {'modifiers': modifiers, 'key': key, 'label': format_hotkey(modifiers, key)}


class HotkeyListener:
    def __init__(self, on_capture, on_status, bindings=None):
        self.on_capture = on_capture
        self.on_status = on_status
        self.bindings = bindings if bindings is not None else bindings_for(DEFAULT_HOTKEY)
        self.thread_id = None
        self.ready = threading.Event()
        self.stopped = threading.Event()
        self.registered = []
        self.thread = threading.Thread(target=self._run, daemon=True, name='capture-hotkeys')

    def start(self):
        self.thread.start()

    def _run(self):
        if sys.platform != 'win32':
            self.on_status('此系统不支持全局快捷键，请使用重新截图按钮。')
            self.ready.set()
            self.stopped.set()
            return
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                      wintypes.UINT, wintypes.UINT]
        user32.GetMessageW.restype = wintypes.BOOL
        msg = wintypes.MSG()
        try:
            # Explicitly create this thread's queue before exposing its id.
            user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
            self.thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
            failed = []
            for identifier, modifiers, key, label in self.bindings:
                if user32.RegisterHotKey(None, identifier, modifiers, key):
                    self.registered.append((identifier, label))
                else:
                    failed.append(f'{label} 注册失败（错误 {ctypes.get_last_error()}）')
            labels = ' / '.join(label for _, label in self.registered)
            status = f'全局快捷键就绪：{labels}' if labels else '全局快捷键均不可用，请使用重新截图按钮。'
            if failed:
                status += '；' + '；'.join(failed)
            self.on_status(status)
            self.ready.set()
            while True:
                result = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if result == 0:
                    break
                if result == -1:
                    raise ctypes.WinError(ctypes.get_last_error())
                if msg.message == 0x312 and any(msg.wParam == i for i, _ in self.registered):
                    self.on_capture()
        except Exception as exc:
            self.on_status(f'全局快捷键异常：{exc}；请使用重新截图按钮。')
        finally:
            for identifier, _ in self.registered:
                user32.UnregisterHotKey(None, identifier)
            self.ready.set()
            self.stopped.set()

    def stop(self):
        if self.thread_id is not None and not self.stopped.is_set():
            ctypes.windll.user32.PostThreadMessageW(self.thread_id, 0x12, 0, 0)
