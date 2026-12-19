import copy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch
import numpy as np
from PIL import Image

from raster import RasterPyramid
from ui import App
from test_panning import prepared_app


class ZoomTests(unittest.TestCase):
    def test_wheel_events_update_camera_but_coalesce_obsolete_renders(self):
        app=prepared_app()
        expected=copy.copy(app.viewport)
        app.root.after.side_effect=[f'after#{i}' for i in range(100)]
        app.calculate=Mock()
        for i in range(12):
            x,y=200+i*15,220+i*4
            expected.zoom(1.2,x,y)
            app.wheel(SimpleNamespace(delta=120,x=x,y=y))
        self.assertEqual(sum(c.args[0]==16 for c in app.root.after.call_args_list),1)
        app.draw.assert_not_called()
        app.calculate.assert_not_called()
        self.assertEqual(app.viewport,expected)
        app.flush_zoom_frame()
        app.draw.assert_called_once()
        self.assertTrue(app._zoom_interacting)
        app.finish_zoom()
        self.assertFalse(app._zoom_interacting)
        self.assertEqual(app.draw.call_count,2)
        self.assertIsNone(app._zoom_settle_after)

    def test_fast_render_covers_view_and_idle_redraw_restores_high_quality_buffer(self):
        app=prepared_app()
        app._zoom_interacting=True
        points=copy.deepcopy(app.plan.export())
        with patch('ui.ImageTk.PhotoImage',return_value=object()) as upload:
            App.draw(app)
            fast_box=app._base_box
            self.assertEqual(app._base_quality,'fast')
            self.assertTrue(app.pan_buffer_covers_view())
            app._zoom_interacting=False
            App.draw(app)
            self.assertEqual(upload.call_count,11)
            self.assertEqual(app._base_quality,'fine')
            self.assertLess(app._base_box[0],fast_box[0])
            self.assertGreater(app._base_box[2],fast_box[2])
        self.assertEqual(app.plan.export(),points)

    def test_fast_and_fine_sampling_align_on_same_map_coordinates(self):
        w,h=1024,768
        pixels=np.zeros((h,w,3),np.uint8)
        pixels[:,:,0]=np.arange(w,dtype=np.float32)[None,:]*255/(w-1)
        pixels[:,:,1]=np.arange(h,dtype=np.float32)[:,None]*255/(h-1)
        pixels[:,:,2]=80
        pyramid=RasterPyramid(Image.fromarray(pixels))
        box=(133.5,177.25,890.75,633.5)
        fast=np.array(pyramid.render(box,(420,260),fast=True)).astype(float)
        fine=np.array(pyramid.render(box,(420,260),fast=False)).astype(float)
        self.assertLessEqual(np.max(np.abs(fast-fine)),2)
        self.assertIs(pyramid.level_for((256,192),(0,0,w,h)),pyramid.levels[2])

    def test_cancel_zoom_drops_all_queued_callbacks_without_changing_camera(self):
        app=prepared_app()
        app.zoom(1.2,250,150)
        camera=copy.copy(app.viewport)
        app.cancel_zoom_render()
        self.assertIsNone(app._zoom_frame_after)
        self.assertIsNone(app._zoom_settle_after)
        self.assertFalse(app._zoom_interacting)
        self.assertEqual(app.viewport,camera)


if __name__=='__main__': unittest.main()
