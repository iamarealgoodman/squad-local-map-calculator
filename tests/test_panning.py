from tempfile import TemporaryDirectory
from types import SimpleNamespace
import sys
import tkinter as tk
import unittest
from unittest.mock import Mock, patch
import numpy as np

from handcursors import create_grab_cursor
from ui import App
from test_targets import Value, make_app


def prepared_app(scale=1.2):
    app=make_app()
    app.root=Mock()
    app.root.after.return_value='after#pan'
    app.canvas.bbox.return_value=(0,0,180,36)
    app.viewport.cx=app.viewport.cy=2048
    app.viewport.scale=scale
    app.show_grid=Value(True)
    app.show_range=Value(True)
    app.show_region=Value(False)
    app.last_region=None
    app.terrain_range=None
    app.minimum_range=51
    app.solutions={}
    app.drag=None
    return app


class PanningTests(unittest.TestCase):
    def test_cursor_grid_label_does_not_rebuild_map_and_hides_on_exit(self):
        app=prepared_app()
        x,y=app.screen_position((150,150))
        app.track_pointer(SimpleNamespace(x=x,y=y))
        app.canvas.itemconfigure.assert_called_with(app._pointer_items[1],text='A1-5-5')
        app.draw.assert_not_called()
        app.hide_pointer()
        self.assertIsNone(app._pointer_items)
        app.canvas.delete.assert_called_with('pointer_coordinate')

    def test_drag_moves_retained_scene_without_image_resizing_or_solving(self):
        app=prepared_app()
        position=(500,900)
        before=app.screen_position(position)
        with patch('ui.ImageTk.PhotoImage',return_value=object()) as upload:
            App.draw(app)
            app.canvas.delete.reset_mock()
            app.calculate=Mock()
            for _ in range(40):
                app.pan_scene(6,3)
            self.assertEqual(upload.call_count,10)
        self.assertEqual(app.canvas.move.call_count,40)
        self.assertTrue(all(call.args in (('grid_axes',),('scale_bar',))
                            for call in app.canvas.delete.call_args_list))
        app.calculate.assert_not_called()
        app.root.after.assert_not_called()
        np.testing.assert_allclose(app.screen_position(position),np.array(before)+(240,120))

    def test_buffer_exhaustion_coalesces_rebuilds_and_release_preserves_final_delta(self):
        app=prepared_app()
        with patch('ui.ImageTk.PhotoImage',return_value=object()):
            App.draw(app)
            app.pan_press(SimpleNamespace(x=100,y=100))
            app.motion(SimpleNamespace(x=950,y=100))
            app.motion(SimpleNamespace(x=955,y=100))
            app.root.after.assert_called_once_with(16,app.finish_pan_render)
            cx=app.viewport.cx
            app.release(SimpleNamespace(x=960,y=100))
            self.assertAlmostEqual(app.viewport.cx,cx-5/app.viewport.scale)
            app.root.after_cancel.assert_called_once_with('after#pan')
            self.assertIsNone(app.drag)

    def test_only_actual_map_panning_changes_the_cursor(self):
        for button in ('press','pan_press'):
            with self.subTest(button=button):
                app=prepared_app()
                app.pan_scene=Mock()
                getattr(app,button)(SimpleNamespace(x=100,y=100))
                app.motion(SimpleNamespace(x=103,y=100))
                app.canvas.configure.assert_not_called()
                app.motion(SimpleNamespace(x=104,y=100))
                app.pan_scene.assert_called_once_with(4,0)
                app.motion(SimpleNamespace(x=108,y=100))
                app.canvas.configure.assert_called_once_with(cursor='grab-test')
                app.release(SimpleNamespace(x=108,y=100))
                app.canvas.configure.assert_called_with(cursor='arrow')

    def test_clicks_and_marker_drags_keep_the_arrow(self):
        app=prepared_app()
        e=SimpleNamespace(x=500,y=300,x_root=500,y_root=300)
        app.popup_map_menu=Mock()
        app.pan_press(e)
        app.release(e)
        app.popup_map_menu.assert_called_once()
        app.press(e)
        app.release(e)
        app.press(e)
        self.assertEqual(app.drag['marker'],('mortar',None))
        moved=SimpleNamespace(x=510,y=300)
        app.motion(moved)
        app.release(moved)
        app.canvas.configure.assert_not_called()

    @unittest.skipUnless(sys.platform=='win32','Windows cursor files')
    def test_real_tk_loads_grab_cursor_and_restores_arrow(self):
        root=tk.Tk()
        root.withdraw()
        try:
            with TemporaryDirectory() as folder:
                app=prepared_app()
                app.grab_cursor=create_grab_cursor(folder)
                app.canvas=tk.Canvas(root,cursor='arrow')
                app.pan_scene=Mock()
                app.pan_press(SimpleNamespace(x=100,y=100))
                self.assertEqual(app.canvas.cget('cursor'),'arrow')
                app.motion(SimpleNamespace(x=110,y=100))
                self.assertEqual(app.canvas.cget('cursor'),app.grab_cursor)
                app.release(SimpleNamespace(x=110,y=100))
                self.assertEqual(app.canvas.cget('cursor'),'arrow')
                app.canvas.destroy()
        finally:
            root.destroy()


if __name__=='__main__': unittest.main()
