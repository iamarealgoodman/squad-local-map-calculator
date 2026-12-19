import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from overlay import format_rows
from ui import App


class OverlayTests(unittest.TestCase):
    def test_format_rows_shows_bearing_mils_distance_and_errors(self):
        targets = [{'id': 1}, {'id': 2}]
        solutions = {
            1: {'bearing': 123.46, 'angle': '1234 密位', 'distance': 856.3},
            2: {'bearing': 250.0, 'distance': 120.0, 'error': '目标超出射程'},
        }
        heading, rows, errors = format_rows(targets, solutions, 'mil')
        self.assertEqual(heading, '密位')
        self.assertEqual(rows[0], ('T1', '123.5°', '1234', '856m'))
        self.assertEqual(rows[1], ('T2', '250.0°', '—', '120m'))
        self.assertEqual(errors, ['T2 目标超出射程'])

    def test_format_rows_uses_elevation_heading_for_degree_weapons(self):
        heading, rows, errors = format_rows(
            [{'id': 3}], {3: {'bearing': 12.34, 'angle': '45.67°', 'distance': 500}}, 'deg')
        self.assertEqual(heading, '仰角')
        self.assertEqual(rows[0], ('T3', '12.3°', '45.67°', '500m'))
        self.assertEqual(errors, [])

    def test_overlay_state_persists_position_and_enabled_flag(self):
        with TemporaryDirectory() as directory, patch('ui.HOME', Path(directory)):
            app = App.__new__(App)
            app.status = Mock()
            app.overlay_state = {'enabled': True, 'x': 120, 'y': 80}
            app.save_overlay_state()
            self.assertEqual(App.load_overlay_state(), {'enabled': True, 'x': 120, 'y': 80})
            (Path(directory) / 'overlay.json').write_text('{bad', 'utf-8')
            self.assertEqual(App.load_overlay_state(), {'enabled': False, 'x': None, 'y': None})

    def test_toggle_overlay_syncs_panel_state_and_remembers_position(self):
        with TemporaryDirectory() as directory, patch('ui.HOME', Path(directory)), \
                patch('ui.TargetOverlay') as overlay_class:
            overlay = overlay_class.return_value
            app = App.__new__(App)
            app.status = Mock()
            app.root = Mock()
            app.overlay = None
            app.overlay_state = {'enabled': False, 'x': None, 'y': None}
            app.plan = Mock(targets=[])
            app.solutions = {}
            app.weapon_options = {}
            app.weapon_choice = Mock(get=Mock(return_value=''))
            app.target_results = Mock()

            app.toggle_overlay()
            overlay_class.assert_called_once_with(app.root, app.close_overlay, app.overlay_moved, None)
            overlay.update_results.assert_called_once_with(app.plan, app.solutions, None)
            self.assertTrue(app.overlay_state['enabled'])
            app.target_results.set_overlay_state.assert_called_with(True)

            app.overlay_moved(240, 160)
            self.assertEqual((app.overlay_state['x'], app.overlay_state['y']), (240, 160))
            self.assertEqual(App.load_overlay_state(), {'enabled': True, 'x': 240, 'y': 160})

            app.toggle_overlay()
            overlay.destroy.assert_called_once_with()
            self.assertIsNone(app.overlay)
            self.assertFalse(app.overlay_state['enabled'])
            app.target_results.set_overlay_state.assert_called_with(False)
            self.assertEqual(App.load_overlay_state()['enabled'], False)


if __name__ == '__main__':
    unittest.main()
