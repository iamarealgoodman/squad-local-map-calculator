import queue
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from hotkeys import (BACKUP_HOTKEY, BACKUP_ID, DEFAULT_HOTKEY, MOD_ALT, MOD_CONTROL,
                     MOD_NOREPEAT, MOD_SHIFT, PRIMARY_ID, bindings_for, hotkey_from_event,
                     normalize_hotkey)
from ui import App


class HotkeyConfigTests(unittest.TestCase):
    def test_default_and_custom_bindings_keep_backup(self):
        self.assertEqual(bindings_for(DEFAULT_HOTKEY), [
            (PRIMARY_ID, MOD_NOREPEAT, 0x77, 'F8'),
            (BACKUP_ID, MOD_NOREPEAT | MOD_CONTROL | MOD_SHIFT, 0x77, 'Ctrl+Shift+F8'),
        ])
        custom = bindings_for({'modifiers': 0, 'key': 0x78, 'label': 'ignored'})
        self.assertEqual(custom[0], (PRIMARY_ID, MOD_NOREPEAT, 0x78, 'F9'))
        self.assertEqual(custom[1][3], 'Ctrl+Shift+F8')
        duplicate = bindings_for(BACKUP_HOTKEY)
        self.assertEqual(len(duplicate), 1)
        self.assertEqual(duplicate[0][3], 'Ctrl+Shift+F8')

    def test_event_capture_builds_canonical_combinations(self):
        with patch('hotkeys._async_modifiers', return_value=0):
            self.assertEqual(
                hotkey_from_event(SimpleNamespace(keysym='F9', keycode=0x78, state=0)),
                {'modifiers': 0, 'key': 0x78, 'label': 'F9'})
            self.assertEqual(
                hotkey_from_event(SimpleNamespace(keysym='f', keycode=0x46, state=0x0005)),
                {'modifiers': MOD_CONTROL | MOD_SHIFT, 'key': 0x46, 'label': 'Ctrl+Shift+F'})
            self.assertIsNone(hotkey_from_event(SimpleNamespace(
                keysym='Control_L', keycode=0x11, state=0x0004)))
            with self.assertRaises(ValueError):
                hotkey_from_event(SimpleNamespace(keysym='a', keycode=0x41, state=0))
        with patch('hotkeys._async_modifiers', return_value=MOD_ALT):
            self.assertEqual(
                hotkey_from_event(SimpleNamespace(keysym='b', keycode=0x42, state=0)),
                {'modifiers': MOD_ALT, 'key': 0x42, 'label': 'Alt+B'})

    def test_normalize_hotkey_rejects_unsafe_or_unknown_keys(self):
        self.assertEqual(normalize_hotkey({'modifiers': MOD_CONTROL, 'key': 0x41}),
                         {'modifiers': MOD_CONTROL, 'key': 0x41, 'label': 'Ctrl+A'})
        self.assertIsNone(normalize_hotkey({'modifiers': 0, 'key': 0x41}))
        self.assertIsNone(normalize_hotkey({'modifiers': 0, 'key': 0xFF}))
        self.assertIsNone(normalize_hotkey('F8'))

    def test_custom_hotkey_persists_and_restarts_listener(self):
        with TemporaryDirectory() as directory, patch('ui.HOME', Path(directory)), \
                patch('ui.HotkeyListener') as listener_class:
            app = App.__new__(App)
            app.status = Mock()
            app.hotkey_status = Mock()
            app.hotkey_hint = Mock()
            app.events = queue.Queue()
            app.hotkey_config = dict(DEFAULT_HOTKEY)
            old_listener = Mock()
            old_listener.thread.is_alive.return_value = False
            app.hotkeys = old_listener
            custom = {'modifiers': 0, 'key': 0x78, 'label': 'F9'}
            self.assertTrue(app.apply_hotkey_config(custom))
            old_listener.stop.assert_called_once_with()
            listener_class.assert_called_once()
            self.assertEqual(listener_class.call_args.kwargs['bindings'], bindings_for(custom))
            listener_class.return_value.start.assert_called_once_with()
            self.assertEqual(app.hotkey_config, custom)
            self.assertEqual(App.load_hotkey_config(), custom)
            app.hotkey_hint.set.assert_called_once_with('右键选点  ·  滚轮缩放  ·  F9 截图定位')
            app.hotkey_status.set.assert_called_with('正在重新注册全局快捷键……')
            (Path(directory) / 'hotkey.json').write_text('{bad', 'utf-8')
            self.assertEqual(App.load_hotkey_config(), DEFAULT_HOTKEY)


if __name__ == '__main__':
    unittest.main()
