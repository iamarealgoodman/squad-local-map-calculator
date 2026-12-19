"""Windows registered hotkeys with a message pump independent of Tk's loop."""
import ctypes
from ctypes import wintypes
import sys
import threading


class HotkeyListener:
    def __init__(self, on_capture, on_status, bindings=None):
        self.on_capture = on_capture
        self.on_status = on_status
        self.bindings = bindings or [
            (0x5343, 0x4000, 0x77, 'F8'),
            (0x5344, 0x4006, 0x77, 'Ctrl+Shift+F8'),
        ]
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
