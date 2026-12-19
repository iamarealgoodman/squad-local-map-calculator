import math
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
import numpy as np
from PIL import Image

from ballistics import HeightField, solve, terrain_reach
from core import DEFAULT_URL, change_map_url, parse_url, reference_bounds
from grid_coords import (keypad_coordinate, keypad_digit, scale_bar_levels,
                         grid_extent, grid_levels, visible_cells, visible_lines)
from mapview import MapViewport
from ui import App
from targets import TargetPlan


MORTAR = dict(gravityScale=1, heightOffset=1, angleType='high', minElevation=[45,88.875])
SHELL = dict(velocity=110, minDistance=51)


class LocalTests(unittest.TestCase):
    def test_game_grid_coordinates_and_zoom_dependent_subdivisions(self):
        self.assertEqual(keypad_coordinate(0,0),'A1-7-7')
        self.assertEqual(keypad_coordinate(150,150),'A1-5-5')
        self.assertEqual(keypad_coordinate(299.9,299.9),'A1-3-3')
        self.assertEqual(keypad_coordinate(300,0),'B1-7-7')
        self.assertEqual(keypad_coordinate(7800,0),'AA1-7-7')
        self.assertEqual([keypad_digit(c,r) for r in range(3) for c in range(3)],
                         [7,8,9,4,5,6,1,2,3])
        self.assertEqual(grid_levels(300,.15),[300])
        self.assertEqual(grid_levels(300,.3),[300,100])
        self.assertEqual(grid_levels(300,.7),[300,100])
        self.assertEqual(grid_levels(300,.75),[300,100])
        self.assertEqual(len(grid_levels(300,.8)),3)
        self.assertEqual(scale_bar_levels(300,.15),[300])
        self.assertEqual(len(scale_bar_levels(300,.8)),3)
        self.assertEqual(scale_bar_levels(300,2),[100,300/9])
        self.assertEqual(scale_bar_levels(300,7.2),[300/9])
        self.assertEqual(grid_extent(3400,3400),(3600,3600))
        self.assertEqual(grid_extent(2400.0001,2400),(2400,2400))
        self.assertEqual(list(visible_lines(0,1,600,100,0,600,True)),[100,200,400,500])
        self.assertEqual(list(visible_cells(-300,1,900,500,300)),[(1,150),(2,400)])
    def test_ballistic_solution_hits_target_in_forward_simulation(self):
        for distance, height in [(100,0),(500,30),(1000,-40)]:
            result = solve(MORTAR, SHELL, (0,0),(distance,0),100,100+height)
            angle = math.radians(result['elevation'])
            flight = result['tof']
            self.assertAlmostEqual(110*math.cos(angle)*flight,distance,places=7)
            self.assertAlmostEqual(1+110*math.sin(angle)*flight-4.89*flight*flight,height,places=7)
            self.assertEqual(result['bearing'],90)
            self.assertGreater(result['elevation'],45)

    def test_bearing_minimum_range_and_unreachable_target(self):
        for target, bearing in [((0,-500),0),((0,500),180),((-500,0),270)]:
            self.assertEqual(solve(MORTAR,SHELL,(0,0),target,0,0)['bearing'],bearing)
        for target in [(0,0),(40,0),(1800,0)]:
            with self.assertRaises(ValueError):
                solve(MORTAR,SHELL,(0,0),target,0,0)

    def test_16bit_height_interpolation_and_nonzero_map_origin(self):
        field=HeightField(np.array([[100,200],[300,400]],np.uint16),(.5,100.5,1,101),.1,-20,'test')
        self.assertAlmostEqual(field.at(50.5,51),5)
        self.assertAlmostEqual(field.at(.5,1),-10)
        with self.assertRaises(ValueError):
            field.at(110,50)

    def test_terrain_reach_extends_downhill_and_contracts_uphill(self):
        field=HeightField(np.array([[0,250,500],[0,250,500]],np.uint16),
                          (0,5000,0,5000),1,0,'slope')
        mortar=(2500,2500)
        boundary,maximum=terrain_reach(MORTAR,SHELL,field,mortar)
        distances=np.linalg.norm(boundary-np.array(mortar),axis=1)
        self.assertEqual(len(boundary),180)
        self.assertGreater(distances[135],distances[0])
        self.assertGreater(distances[0],distances[45])
        self.assertAlmostEqual(maximum,distances.max())
        for target in boundary:
            solve(MORTAR,SHELL,mortar,target,field.at(*mortar),field.at(*target))

    def test_terrain_reach_is_clipped_to_map_boundary(self):
        field=HeightField(np.zeros((2,2),np.uint16),(-4000,8000,-4000,8000),1,0,'flat')
        mortar=(300,2000)
        boundary,maximum=terrain_reach(MORTAR,SHELL,field,mortar,bounds=(0,4000,0,4000))
        self.assertEqual(boundary.shape,(180,2))
        self.assertTrue(np.all(boundary[:,0] >= -1e-6))
        self.assertTrue(np.all(boundary[:,0] <= 4000+1e-6))
        self.assertTrue(np.all(boundary[:,1] >= -1e-6))
        self.assertTrue(np.all(boundary[:,1] <= 4000+1e-6))
        np.testing.assert_allclose(boundary[135],(0,2000),atol=1e-6)
        self.assertAlmostEqual(maximum,max(np.linalg.norm(boundary-np.array(mortar),axis=1)))

    def test_camera_cursor_anchor_stays_fixed_after_zoom_and_pan_roundtrip(self):
        v=MapViewport(1200,700)
        v.fit((2000,1500,3000,2500))
        anchor=v.to_image(800,250)
        v.zoom(2,800,250)
        np.testing.assert_allclose(v.to_image(800,250),anchor)
        v.pan(120,-80)
        point=(2400,1900)
        np.testing.assert_allclose(v.to_image(*v.to_screen(*point)),point)

    def test_recognized_region_transforms_to_original_map_not_screenshot(self):
        r=SimpleNamespace(matrix=np.array([[2,0,-200],[0,2,-100]]),reference_size=(4096,4096))
        self.assertEqual(reference_bounds(r,(1100,800,1600,1300)),(2000,1500,3000,2500))

    def test_manual_map_switch_removes_old_positions_and_layer(self):
        _,params=parse_url(change_map_url(DEFAULT_URL,'narva'))
        self.assertEqual(params['map'],'narva')
        self.assertEqual(params['w'],'Mortar')
        self.assertNotIn('m',params)
        self.assertNotIn('t',params)
        self.assertNotIn('layer',params)

    def test_original_map_can_be_selected_without_any_screenshot(self):
        app=App.__new__(App)
        app.reference=Image.new('RGB',(4096,4096))
        app.meta={'w':4680,'h':4680}
        app.viewport=MapViewport(1000,600)
        app.viewport.fit((0,0,4096,4096))
        app.capture_pending=False
        app.canvas=Mock()
        app.drag=None
        app.points={'m':None,'t':None}
        app.plan=TargetPlan()
        app.mode=Mock()
        app.mode.get.return_value='m'
        app.update_coords=app.calculate=app.draw=app.save=Mock()
        app.refresh_plan=Mock(side_effect=app.sync_points)
        app.press(SimpleNamespace(x=500,y=300))
        app.release(SimpleNamespace(x=500,y=300))
        np.testing.assert_allclose(app.points['m'],(2340,2340))
        app.mode.set.assert_called_with('t')


if __name__=='__main__':
    unittest.main()
