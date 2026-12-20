import sys
import tkinter as tk
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import overlay as overlay_module
from overlay import TargetOverlay, format_rows
from target_results import TargetResultsPanel
from ui import App


class OverlayTests(unittest.TestCase):
    def test_format_rows_shows_bearing_mils_distance_and_errors(self):
        targets = [{'id': 1}, {'id': 2}]
        solutions = {
            1: {'bearing': 123.46, 'angle': '1234 密位', 'distance': 856.3},
            2: {'bearing': 250.0, 'distance': 120.0, 'error': '目标超出射程'},
        }
        labels = {1: 'E4-6-7', 2: 'D6-8-7'}
        heading, rows, errors = format_rows(targets, solutions, 'mil', labels)
        self.assertEqual(heading, '密位')
        self.assertEqual(rows[0], ('E4-6-7', '123.5°', '1234', '856m'))
        self.assertEqual(rows[1], ('D6-8-7', '250.0°', '—', '120m'))
        self.assertEqual(errors, ['D6-8-7 目标超出射程'])

    def test_format_rows_uses_elevation_heading_for_degree_weapons(self):
        heading, rows, errors = format_rows(
            [{'id': 3}], {3: {'bearing': 12.34, 'angle': '45.67°', 'distance': 500}}, 'deg',
            {3: 'J10-9-9'})
        self.assertEqual(heading, '仰角')
        self.assertEqual(rows[0], ('J10-9-9', '12.3°', '45.67°', '500m'))
        self.assertEqual(errors, [])

    def test_overlay_state_persists_position_enabled_and_locked_flags(self):
        with TemporaryDirectory() as directory, patch('ui.HOME', Path(directory)):
            app = App.__new__(App)
            app.status = Mock()
            app.overlay_state = {'enabled': True, 'x': 120, 'y': 80, 'locked': True}
            app.save_overlay_state()
            self.assertEqual(App.load_overlay_state(),
                             {'enabled': True, 'x': 120, 'y': 80, 'locked': True})
            (Path(directory) / 'overlay.json').write_text(
                '{"enabled": true, "x": 12, "y": 34}', 'utf-8')
            self.assertEqual(App.load_overlay_state(),
                             {'enabled': True, 'x': 12, 'y': 34, 'locked': False})
            (Path(directory) / 'overlay.json').write_text('{bad', 'utf-8')
            self.assertEqual(App.load_overlay_state(),
                             {'enabled': False, 'x': None, 'y': None, 'locked': False})

    def test_toggle_overlay_syncs_panel_state_and_remembers_position(self):
        with TemporaryDirectory() as directory, patch('ui.HOME', Path(directory)), \
                patch('ui.TargetOverlay') as overlay_class:
            overlay = overlay_class.return_value
            app = App.__new__(App)
            app.status = Mock()
            app.root = Mock()
            app.overlay = None
            app.overlay_state = {'enabled': False, 'x': None, 'y': None, 'locked': False}
            app.plan = Mock(targets=[])
            app.solutions = {}
            app.weapon_options = {}
            app.weapon_choice = Mock(get=Mock(return_value=''))
            app.target_results = Mock()

            app.toggle_overlay()
            overlay_class.assert_called_once_with(
                app.root, app.close_overlay, app.overlay_moved, None,
                on_lock=app.overlay_lock_changed, locked=False)
            overlay.update_results.assert_called_once_with(app.plan, app.solutions, None, {})
            self.assertTrue(app.overlay_state['enabled'])
            app.target_results.set_overlay_state.assert_called_with(True)
            app.target_results.set_overlay_locked.assert_called_with(False)

            app.overlay_moved(240, 160)
            self.assertEqual((app.overlay_state['x'], app.overlay_state['y']), (240, 160))
            self.assertEqual(App.load_overlay_state(),
                             {'enabled': True, 'x': 240, 'y': 160, 'locked': False})

            app.toggle_overlay()
            overlay.destroy.assert_called_once_with()
            self.assertIsNone(app.overlay)
            self.assertFalse(app.overlay_state['enabled'])
            self.assertFalse(app.overlay_state['locked'])
            app.target_results.set_overlay_state.assert_called_with(False)
            self.assertEqual(App.load_overlay_state()['enabled'], False)

    def test_locked_overlay_is_unlocked_from_the_main_program(self):
        with TemporaryDirectory() as directory, patch('ui.HOME', Path(directory)), \
                patch('ui.TargetOverlay') as overlay_class:
            overlay = overlay_class.return_value
            app = App.__new__(App)
            app.status = Mock()
            app.root = Mock()
            app.overlay = None
            app.overlay_state = {'enabled': False, 'x': None, 'y': None, 'locked': False}
            app.plan = Mock(targets=[])
            app.solutions = {}
            app.weapon_options = {}
            app.weapon_choice = Mock(get=Mock(return_value=''))
            app.target_results = Mock()
            app.toggle_overlay()
            overlay.reset_mock()
            app.target_results.reset_mock()

            # The overlay latches itself and only reports the state to the main UI.
            overlay.set_locked(True)
            overlay.reset_mock()
            app.overlay_lock_changed(True)
            self.assertTrue(app.overlay_state['enabled'])
            self.assertTrue(app.overlay_state['locked'])
            app.target_results.set_overlay_locked.assert_called_with(True)
            self.assertTrue(App.load_overlay_state()['locked'])

            # The main panel button unlocks instead of closing the overlay.
            app.toggle_overlay()
            overlay.set_locked.assert_called_once_with(False)
            overlay.destroy.assert_not_called()
            self.assertIs(app.overlay, overlay)
            self.assertTrue(app.overlay_state['enabled'])
            self.assertFalse(app.overlay_state['locked'])
            app.target_results.set_overlay_locked.assert_called_with(False)
            self.assertIn('已解锁', app.status.set.call_args.args[0])

            app.toggle_overlay()
            overlay.destroy.assert_called_once_with()
            self.assertIsNone(app.overlay)

    def test_main_panel_button_reflects_overlay_lock_state(self):
        panel = TargetResultsPanel.__new__(TargetResultsPanel)
        panel.overlay_button = Mock()
        panel.overlay_active = False
        panel.overlay_locked = False
        panel.set_overlay_state(True)
        self.assertEqual(panel.overlay_button.configure.call_args.kwargs['text'], '关闭置顶显示')
        panel.set_overlay_locked(True)
        self.assertEqual(panel.overlay_button.configure.call_args.kwargs['text'], '解锁悬浮窗')
        panel.set_overlay_locked(False)
        self.assertEqual(panel.overlay_button.configure.call_args.kwargs['text'], '关闭置顶显示')
        panel.set_overlay_state(False)
        self.assertEqual(panel.overlay_button.configure.call_args.kwargs['text'], '置顶显示')

    @unittest.skipUnless(sys.platform == 'win32', 'Windows native mouse pass-through')
    def test_overlay_lock_sets_click_through_and_main_unlock_clears_it(self):
        root = tk.Tk()
        root.withdraw()
        changes = []
        overlay = TargetOverlay(root, lambda: None, on_lock=changes.append)
        try:
            self.assertEqual(overlay.window.title(), '目标解算 · 置顶显示')
            overlay._lock_clicked()
            self.assertTrue(overlay.locked)
            self.assertEqual(changes, [True])
            style = overlay._extended_style()
            self.assertTrue(style & overlay_module.WS_EX_TRANSPARENT)
            self.assertTrue(style & overlay_module.WS_EX_NOACTIVATE)
            self.assertTrue(style & overlay_module.WS_EX_LAYERED)

            # Programmatic unlock is what the main program button invokes.
            overlay.set_locked(False)
            self.assertFalse(overlay.locked)
            self.assertEqual(changes, [True])
            style = overlay._extended_style()
            self.assertFalse(style & overlay_module.WS_EX_TRANSPARENT)
            self.assertFalse(style & overlay_module.WS_EX_NOACTIVATE)
        finally:
            overlay.destroy()
            root.destroy()


if __name__ == '__main__':
    unittest.main()
