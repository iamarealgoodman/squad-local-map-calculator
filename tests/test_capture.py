import ctypes
from ctypes import wintypes
import queue
import sys
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import Mock
from types import SimpleNamespace

from app import App
from hotkeys import HotkeyListener, PRIMARY_ID
from targets import TargetPlan


class ResetTests(unittest.TestCase):
    def app_state(self):
        app = App.__new__(App)
        app.root = Mock()
        app.generation = 7
        app.busy = True
        app.capture_pending = True
        app.capture_after = 'after#123'
        app.image = object()
        app.registration = object()
        app.points = {'m': (1, 2), 't': (3, 4)}
        app.plan = TargetPlan(mortar=(1,2))
        app.plan.add((3,4))
        app.markers = {'m': (20, 30), 't': (50, 60)}
        app.drag = {'moved': True, 'marker': None}
        app.canvas = Mock()
        app.mode = Mock()
        app.status = Mock()
        app.coords = Mock()
        app.capture_status = Mock()
        app.draw = Mock()
        app.calculate = Mock()
        app.save = Mock()
        return app

    def test_clear_invalidates_matching_and_cancels_pending_capture(self):
        app = self.app_state()
        app.clear_image()
        self.assertEqual(app.generation, 8)
        self.assertFalse(app.busy)
        self.assertFalse(app.capture_pending)
        self.assertIsNone(app.image)
        self.assertIsNone(app.registration)
        self.assertIsNone(app.capture_after)
        self.assertEqual(app.points, {'m': None, 't': None})
        self.assertEqual(app.markers, {})
        app.root.after_cancel.assert_called_once_with('after#123')
        app.mode.set.assert_called_with('m')

    def test_reset_points_preserves_screenshot_and_registration(self):
        app = self.app_state()
        image, registration = app.image, app.registration
        app.clear_points()
        self.assertIs(app.image, image)
        self.assertIs(app.registration, registration)
        self.assertEqual(app.points, {'m': None, 't': None})
        self.assertEqual(app.markers, {})

    def test_new_capture_can_replace_in_flight_matching(self):
        app = self.app_state()
        app.capture_pending = False
        app.capture(hotkey=True)
        self.assertIsNone(app.drag)
        app.canvas.configure.assert_called_once_with(cursor='arrow')
        self.assertEqual(app.generation, 8)
        self.assertFalse(app.busy)
        self.assertTrue(app.capture_pending)
        self.assertIsNone(app.registration)
        app.root.after.assert_called_once_with(180, app.finish_capture)

@unittest.skipUnless(sys.platform == 'win32', 'Windows message queue test')
class HotkeyTests(unittest.TestCase):
    def test_dedicated_thread_receives_messages_while_tk_pumps(self):
        root = tk.Tk()
        root.withdraw()
        received = threading.Event()
        status = queue.Queue()
        # Use an unusual key combination so this test does not reserve the app's F8.
        listener = HotkeyListener(received.set, status.put,
                                  bindings=[(0x5399, 0x4007, 0x87, 'Test F24')])
        try:
            listener.start()
            self.assertTrue(listener.ready.wait(2))
            self.assertEqual(listener.registered, [(0x5399, 'Test F24')])
            self.assertTrue(ctypes.windll.user32.PostThreadMessageW(
                listener.thread_id, 0x312, 0x5399, 0))
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and not received.is_set():
                root.update()
                received.wait(.01)
            self.assertTrue(received.is_set(), 'Tk must not consume the hotkey message')
            received.clear()
            self.assertTrue(ctypes.windll.user32.PostThreadMessageW(
                listener.thread_id, 0x312, 0x5399, 0))
            self.assertTrue(received.wait(1), 'Repeated captures must work')
        finally:
            listener.stop()
            self.assertTrue(listener.stopped.wait(2))
            root.destroy()
        # The key must be available for another instance after shutdown.
        self.assertTrue(ctypes.windll.user32.RegisterHotKey(None, 0x5398, 0x4007, 0x87))
        ctypes.windll.user32.UnregisterHotKey(None, 0x5398)

    def test_hotkey_callback_dispatches_the_single_mark_action(self):
        root = tk.Tk()
        root.withdraw()
        actions = queue.Queue()
        status = queue.Queue()
        listener = HotkeyListener(lambda: actions.put('legacy'), status.put, bindings=[
            (PRIMARY_ID, 0x4007, 0x87, 'Test mark'),
        ], on_action=actions.put)
        try:
            listener.start()
            self.assertTrue(listener.ready.wait(2))
            self.assertEqual(listener.registered, [(PRIMARY_ID, 'Test mark')])
            self.assertTrue(ctypes.windll.user32.PostThreadMessageW(
                listener.thread_id, 0x312, PRIMARY_ID, 0))
            self.assertEqual(actions.get(timeout=2), 'mark')
        finally:
            listener.stop()
            self.assertTrue(listener.stopped.wait(2))
            root.destroy()


if __name__ == '__main__':
    unittest.main()
