import unittest
from unittest.mock import Mock, patch

from PIL import Image

from pointer_marking import (ACTION_MORTAR, ACTION_TARGET, MAP_EDGE_MARGIN, frame_point,
                             inside_map_panel, pointer_map_position)
from targets import TargetPlan
from ui import App


class FakeRegistration:
    def point(self, x, y):
        return x * 10.0, y * 15.0


class BrokenRegistration:
    def point(self, x, y):
        raise ValueError('这个位置离已匹配区域太远。')


class Value:
    def __init__(self, value=None):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class PointerConversionTests(unittest.TestCase):
    def test_desktop_cursor_is_relative_to_the_captured_monitor(self):
        bounds = (-1920, 40, 0, 1120)
        frame = (1920, 1080)
        self.assertEqual(frame_point((-1900, 65), bounds, frame), (20, 25))
        self.assertIsNone(frame_point((-2000, 65), bounds, frame))
        self.assertIsNone(frame_point((-1900, 65), bounds, (1920, 1040)))
        self.assertIsNone(frame_point(None, bounds, frame))
        self.assertIsNone(frame_point((0, 0), None, frame))

    def test_only_verified_map_interior_accepts_a_mark(self):
        bounds = (59, 56, 1136, 1128)
        self.assertTrue(inside_map_panel((500, 500), bounds))
        self.assertTrue(inside_map_panel((59 + MAP_EDGE_MARGIN, 56 + MAP_EDGE_MARGIN), bounds))
        self.assertFalse(inside_map_panel((58, 500), bounds))
        self.assertFalse(inside_map_panel((500, 1128 - MAP_EDGE_MARGIN + 1), bounds))
        self.assertFalse(inside_map_panel(None, bounds))
        self.assertFalse(inside_map_panel((500, 500), None))

    def test_pointer_is_transformed_by_the_same_registration_as_the_map(self):
        registration = FakeRegistration()
        bounds = (0, 0, 200, 150)
        self.assertEqual(pointer_map_position(registration, bounds, (25, 30)), (250.0, 450.0))
        self.assertIsNone(pointer_map_position(registration, bounds, (2, 30)))
        self.assertIsNone(pointer_map_position(None, bounds, (25, 30)))


class PointerMarkTests(unittest.TestCase):
    def app_state(self, registration=None):
        app = App.__new__(App)
        app.plan = TargetPlan()
        app.mode = Value('m')
        app.meta = {'w': 2000, 'h': 2000, 'slug': 'test', 'grid': {'cell': 300}}
        app.status = Mock()
        app.capture_status = Mock()
        app.refresh_plan = Mock(side_effect=app.sync_points)
        app.registration = registration or FakeRegistration()
        app.map_bounds = (0, 0, 200, 150)
        return app

    @staticmethod
    def pending(action, point=(25, 30), cursor=(100, 100)):
        return {'action': action, 'cursor': cursor, 'image_point': point, 'token': 1}

    def test_target_mark_adds_a_grid_labelled_target_at_the_pointer(self):
        app = self.app_state()
        app.finish_pointer_mark(self.pending(ACTION_TARGET), '已定位。')
        self.assertEqual(app.plan.targets, [{'id': 1, 'position': (250.0, 450.0)}])
        self.assertEqual(app.points['t'], (250.0, 450.0))
        self.assertIsNone(app.plan.mortar)
        app.refresh_plan.assert_called_once_with()
        self.assertIn('目标 A2-6-5', app.status.set.call_args.args[0])
        self.assertIn('250.0, 450.0', app.status.set.call_args.args[0])
        self.assertIn('A2-6-5', app.capture_status.set.call_args.args[0])

    def test_mortar_mark_sets_mortar_and_keeps_targets(self):
        app = self.app_state()
        app.plan.add((100, 200))
        app.finish_pointer_mark(self.pending(ACTION_MORTAR, point=(30, 40)), '已定位。')
        self.assertEqual(app.plan.mortar, (300.0, 600.0))
        self.assertEqual(app.plan.targets, [{'id': 1, 'position': (100, 200)}])
        self.assertEqual(app.mode.get(), 't')
        self.assertIn('设置炮位', app.status.set.call_args.args[0])
        self.assertIn('射程已更新', app.status.set.call_args.args[0])

    def test_single_hotkey_first_sets_mortar_then_adds_targets(self):
        app = self.app_state()
        first = app.selected_mark_action()
        self.assertEqual(first, ACTION_MORTAR)
        app.finish_pointer_mark(self.pending(first), '已定位。')
        self.assertEqual(app.plan.mortar, (250.0, 450.0))
        self.assertEqual(app.plan.targets, [])
        second = app.selected_mark_action()
        self.assertEqual(second, ACTION_TARGET)
        app.finish_pointer_mark(self.pending(second, point=(30, 40)), '已定位。')
        self.assertEqual(app.plan.mortar, (250.0, 450.0))
        self.assertEqual(len(app.plan.targets), 1)
        self.assertEqual(app.plan.targets[0]['position'], (300.0, 600.0))

    def test_pointer_outside_map_or_missing_only_locates_view(self):
        for point, cursor, reason in (
                ((2, 30), (100, 100), '鼠标不在可见地图内'),
                ((25, 30), None, '未能读取鼠标位置')):
            with self.subTest(reason=reason):
                app = self.app_state()
                app.finish_pointer_mark(self.pending(ACTION_TARGET, point, cursor), '已定位。')
                self.assertIsNone(app.plan.mortar)
                self.assertEqual(app.plan.targets, [])
                app.refresh_plan.assert_not_called()
                message = app.status.set.call_args.args[0]
                self.assertIn('已定位', message)
                self.assertIn(reason, message)

    def test_rejected_transform_does_not_add_a_guess(self):
        app = self.app_state(BrokenRegistration())
        app.finish_pointer_mark(self.pending(ACTION_TARGET), '已定位。')
        self.assertEqual(app.plan.targets, [])
        self.assertIn('未标点', app.status.set.call_args.args[0])
        self.assertIn('离已匹配区域太远', app.status.set.call_args.args[0])

    def test_locator_without_mark_request_keeps_original_status(self):
        app = self.app_state()
        app.finish_pointer_mark(None, '已定位到截图范围。')
        app.status.set.assert_called_once_with('已定位到截图范围。')
        self.assertEqual(app.plan.targets, [])

    def test_capture_frame_keeps_cursor_pixel_until_matching_finishes(self):
        app = self.app_state()
        app.capture_after = None
        app.capture_pending = True
        app.closed = False
        app.root = Mock()
        app.overlay = None
        app.set_image = Mock()
        app.pending_mark = self.pending(ACTION_TARGET, point=None, cursor=(-1900, 65))
        with patch('ui.capture_monitor', return_value=Image.new('RGB', (1920, 1080))), \
                patch('ui.foreground_monitor_bounds', return_value=(-1920, 40, 0, 1120)):
            app.finish_capture()
        self.assertEqual(app.pending_mark['image_point'], (20, 25))
        app.set_image.assert_called_once()
        self.assertFalse(app.capture_pending)
        app.root.deiconify.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
