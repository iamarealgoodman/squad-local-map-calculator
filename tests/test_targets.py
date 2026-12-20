import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import numpy as np
from PIL import Image

from ballistics import HeightField, range_limits, solve
from core import DEFAULT_URL
from mapview import MapViewport
from targets import TargetPlan
from ui import App, DEFAULT_APPEARANCE


class Value:
    def __init__(self, value=None): self.value=value
    def get(self): return self.value
    def set(self, value): self.value=value


WEAPON = dict(name='Mortar',unit='mil',gravityScale=1,heightOffset=1,
              angleType='high',minElevation=[45,88.875],
              shells=[dict(name='default',velocity=110,minDistance=51,moa=50)])


def make_app():
    app=App.__new__(App)
    app.plan=TargetPlan()
    app.other_plans={}
    app.map_selected=True
    app.points={'m':None,'t':None}
    app.mode=Value('m')
    app.result=Value()
    app.coords=Value()
    app.status=Value()
    app.weapon_options={'Mortar':WEAPON}
    app.weapon_choice=Value('Mortar')
    app.shell_choice=Value('default')
    app.height=HeightField(np.zeros((2,2),np.uint16),(0,2000,0,2000),1,0,'flat')
    app.reference=Image.new('RGB',(4096,4096))
    app.meta={'w':2000,'h':2000}
    app.viewport=MapViewport(1000,600)
    app.viewport.fit((0,0,4096,4096))
    app.url=DEFAULT_URL
    app.draw=Mock()
    app.canvas=Mock()
    app.drag=None
    app.grab_cursor='grab-test'
    app.save=Mock()
    app.capture_pending=False
    app.show_spread=Value(True)
    return app


class MultiTargetTests(unittest.TestCase):
    def test_copy_result_only_copies_requested_target_bearing_and_elevation(self):
        app=make_app()
        app.root=Mock()
        app.target_results=Mock()
        app.calculate()
        app.copy_result()
        app.root.clipboard_clear.assert_not_called()
        app.set_mortar((1000,1000))
        app.add_target((1400,1000))
        app.add_target((1000,1500))
        app.copy_result(1)
        app.root.clipboard_append.assert_called_once_with(f'90.0°  {app.solutions[1]["angle"]}')
        app.target_results.show_copied.assert_called_once_with(1)
        self.assertEqual(app.plan.active_id,2)
        app.delete_target(1)
        app.delete_target(2)
        self.assertEqual(app.target_results.update_results.call_args.args[1],{})

    def test_multiple_targets_solve_independently_and_mortar_move_updates_all(self):
        app=make_app()
        app.set_mortar((1000,1000))
        self.assertIn('地形最远射程',app.result.get())
        self.assertIsNotNone(app.terrain_range)
        reach=app.terrain_range
        app.add_target((1400,1000))
        app.add_target((1000,1500))
        self.assertEqual(len(app.plan.targets),2)
        self.assertEqual(app.solutions[1]['bearing'],90)
        self.assertEqual(app.solutions[2]['bearing'],180)
        self.assertEqual(app.solutions[1]['distance'],400)
        self.assertEqual(app.solutions[2]['distance'],500)
        self.assertIs(app.terrain_range,reach)
        app.set_mortar((900,1000))
        self.assertIsNot(app.terrain_range,reach)
        self.assertEqual(app.solutions[1]['distance'],500)
        self.assertGreater(app.solutions[2]['distance'],500)

    def test_deleting_and_moving_one_target_preserves_other_positions_and_ids(self):
        app=make_app()
        app.set_mortar((1000,1000))
        app.add_target((1400,1000))
        app.add_target((1000,1500))
        app.delete_target(1)
        self.assertEqual(app.plan.targets,[{'id':2,'position':(1000,1500)}])
        app.move_active_target((1100,1500))
        app.add_target((1300,1300))
        self.assertEqual([t['id'] for t in app.plan.targets],[2,3])
        self.assertEqual(app.plan.targets[0]['position'],(1100,1500))

    def test_right_click_opens_menu_without_placing_and_right_drag_only_pans(self):
        app=make_app()
        app.popup_map_menu=Mock()
        e=SimpleNamespace(x=500,y=300,x_root=700,y_root=500)
        app.pan_press(e)
        app.release(e)
        app.popup_map_menu.assert_called_once()
        self.assertIsNone(app.plan.mortar)
        self.assertFalse(app.plan.targets)
        app.popup_map_menu.reset_mock()
        app.pan_press(e)
        app.motion(SimpleNamespace(x=600,y=350))
        app.release(SimpleNamespace(x=600,y=350))
        app.popup_map_menu.assert_not_called()
        self.assertFalse(app.plan.targets)

    def test_clicking_existing_target_selects_it_without_adding_or_moving_mortar(self):
        app=make_app()
        app.set_mortar((1000,1000))
        app.add_target((1400,1000))
        app.add_target((1000,1500))
        app.mode.set('m')
        x,y=app.screen_position((1400,1000))
        e=SimpleNamespace(x=x,y=y)
        app.press(e)
        app.release(e)
        self.assertEqual(app.plan.active_id,1)
        self.assertEqual(len(app.plan.targets),2)
        self.assertEqual(app.plan.mortar,(1000,1000))

    def test_plan_persistence_roundtrip_and_clear_does_not_restore_stale_url_points(self):
        app=make_app()
        app.set_mortar((1000,1000))
        app.add_target((1400,1000))
        app.add_target((1000,1500))
        with TemporaryDirectory() as directory, patch('ui.HOME',Path(directory)):
            App.save(app)
            restored=App.load_plan(app)
            self.assertEqual(restored.export(),app.plan.export())
            app.plan.clear()
            app.sync_points()
            App.save(app)
            data=json.loads((Path(directory)/'settings.json').read_text('utf-8'))
            self.assertNotIn('m=',data['url'])
            self.assertNotIn('t=',data['url'])
            self.assertEqual(App.load_plan(app).export(),app.plan.export())

    def test_scene_contains_range_rings_two_connections_and_bearing_elevation_labels(self):
        app=make_app()
        app.set_mortar((1000,1000))
        app.add_target((1400,1000))
        app.add_target((1000,1500))
        app.canvas=Mock()
        app.canvas.bbox.return_value=(0,0,180,36)
        app.show_grid=Value(False)
        app.show_range=Value(True)
        app.show_region=Value(False)
        app.last_region=None
        app.appearance={'mortar':'#123456', 'target':'#abcdef',
                        'range':'#f0a020', 'minimum_range':'#aa0066'}
        with patch('ui.ImageTk.PhotoImage',return_value=object()):
            App.draw(app)
        arrows=[c for c in app.canvas.create_line.call_args_list if c.kwargs.get('arrow')]
        self.assertEqual(len(arrows),2)
        ellipses=[c for c in app.canvas.create_polygon.call_args_list if c.kwargs.get('outline')==app.appearance['target']]
        self.assertEqual(len(ellipses),2)
        for target, ellipse in zip(app.plan.targets,ellipses):
            solution=app.solutions[target['id']]
            points=np.array(ellipse.args).reshape(-1,2)
            scale=app.viewport.scale * app.reference.width / app.meta['w']
            horizontal=solution['bearing']==90
            expected=np.array((solution['spread_v'],solution['spread_h']) if horizontal else
                              (solution['spread_h'],solution['spread_v']))*scale
            np.testing.assert_allclose(np.ptp(points,axis=0)/2,expected)
        labels={c.kwargs.get('text',''): c for c in app.canvas.create_text.call_args_list}
        self.assertIn('炮位',labels)
        self.assertFalse(any('最远' in label for label in labels))
        mortar_x,mortar_y=app.screen_position(app.plan.mortar)
        for target in app.plan.targets:
            solution=app.solutions[target['id']]
            target_x,target_y=app.screen_position(target['position'])
            number_label=labels[app.target_label(target['id'])]
            self.assertEqual(number_label.kwargs['anchor'],'s')
            self.assertEqual(number_label.kwargs['fill'],app.appearance['target'])
            self.assertEqual(number_label.args[0],target_x)
            self.assertLess(number_label.args[1],target_y)
            bearing=solution['bearing']
            angle=solution['angle'].replace(' 密位','')
            marker_label=labels[f'{bearing:.1f}°  {angle}']
            self.assertEqual(marker_label.kwargs['anchor'],'n')
            self.assertEqual(marker_label.args[0],target_x)
            self.assertGreater(marker_label.args[1],target_y)
            distance_label=labels[f'{solution["distance"]:.0f}m']
            self.assertEqual(distance_label.args,((mortar_x+target_x)/2,(mortar_y+target_y)/2))
        boundary=next(c for c in app.canvas.create_polygon.call_args_list if c.kwargs.get('dash')==(18,8))
        self.assertEqual(len(boundary.args),360)
        self.assertEqual(boundary.kwargs['outline'],app.appearance['range'])
        np.testing.assert_allclose(boundary.args[:2],app.screen_position(app.terrain_range[0][0]))
        self.assertTrue(any(c.kwargs.get('dash')==(4,4) and c.kwargs.get('outline')==app.appearance['minimum_range']
                            for c in app.canvas.create_oval.call_args_list))
        self.assertTrue(any(c.kwargs.get('outline')==app.appearance['mortar'] for c in app.canvas.create_oval.call_args_list))

    def test_target_can_be_converted_to_mortar_without_a_previous_mortar(self):
        app=make_app()
        app.root=Mock()
        app.add_target((1400,1000))
        label=app.target_label(1)
        self.assertEqual(label,'E4-6-7')
        with patch('ui.messagebox.askyesno') as ask:
            self.assertTrue(app.convert_target_to_mortar(1))
        ask.assert_not_called()
        self.assertEqual(app.plan.mortar,(1400,1000))
        self.assertEqual(app.plan.targets,[])
        self.assertEqual(app.mode.get(),'t')
        self.assertIn(f'目标 {label} 设为炮位',app.status.get())

    def test_converting_target_to_mortar_confirms_before_replacing_existing_mortar(self):
        app=make_app()
        app.root=Mock()
        app.set_mortar((1000,1000))
        app.add_target((1400,1000))
        label=app.target_label(1)
        with patch('ui.messagebox.askyesno',return_value=False) as ask:
            self.assertFalse(app.convert_target_to_mortar(1))
        self.assertIn(label,ask.call_args.args[1])
        self.assertIn('清除当前炮位',ask.call_args.args[1])
        self.assertEqual(app.plan.mortar,(1000,1000))
        self.assertEqual(len(app.plan.targets),1)
        self.assertIn('已取消',app.status.get())
        with patch('ui.messagebox.askyesno',return_value=True):
            self.assertTrue(app.convert_target_to_mortar(1))
        self.assertEqual(app.plan.mortar,(1400,1000))
        self.assertEqual(app.plan.targets,[])
        self.assertEqual(app.mode.get(),'t')
        self.assertIn('原炮位已清除',app.status.get())

    def test_mortar_can_be_converted_to_target_and_sequence_restarts(self):
        app=make_app()
        app.root=Mock()
        app.set_mortar((1400,1000))
        app.add_target((1000,1500))
        identifier=app.mortar_to_target()
        self.assertEqual(identifier,2)
        self.assertIsNone(app.plan.mortar)
        self.assertEqual([t['position'] for t in app.plan.targets],[(1000,1500),(1400,1000)])
        self.assertEqual(app.mode.get(),'m')
        self.assertIn('E4-6-7',app.status.get())

    def test_right_click_marker_menu_offers_role_conversion(self):
        app=make_app()
        app.root=Mock()
        app.set_mortar((1000,1000))
        app.add_target((1400,1000))
        x,y=app.screen_position((1400,1000))
        menu=Mock()
        with patch('ui.tk.Menu',return_value=menu):
            app.popup_map_menu(SimpleNamespace(x=x,y=y,x_root=700,y_root=500),(1400,1000))
        labels=[call.kwargs['label'] for call in menu.add_command.call_args_list]
        self.assertEqual(labels,[
            '将 E4-6-7 设为炮位（清除原炮位）',
            '选中 E4-6-7',
            '删除 E4-6-7',
        ])
        mx,my=app.screen_position((1000,1000))
        menu.reset_mock()
        with patch('ui.tk.Menu',return_value=menu):
            app.popup_map_menu(SimpleNamespace(x=mx,y=my,x_root=700,y_root=500),(1000,1000))
        labels=[call.kwargs['label'] for call in menu.add_command.call_args_list]
        self.assertEqual(labels,['将炮位转为目标'])

    def test_appearance_loads_custom_colors_and_uses_defaults_for_invalid_values(self):
        with TemporaryDirectory() as directory, patch('ui.HOME',Path(directory)):
            self.assertEqual(App.load_appearance(),DEFAULT_APPEARANCE)
            (Path(directory)/'appearance.json').write_text(json.dumps({'mortar':'#112233','target':'invalid'}), 'utf-8')
            self.assertEqual(App.load_appearance(),dict(DEFAULT_APPEARANCE,mortar='#112233'))

    def test_reference_maximum_range_brackets_reachability(self):
        shell=WEAPON['shells'][0]
        minimum,maximum=range_limits(WEAPON,shell)
        self.assertGreaterEqual(minimum,51)
        self.assertTrue(1230<maximum<1250)
        solve(WEAPON,shell,(0,0),(maximum-2,0),0,0)
        with self.assertRaises(ValueError):
            solve(WEAPON,shell,(0,0),(maximum+3,0),0,0)

    def test_mortar_drag_updates_all_targets_without_panning_and_saves_on_release(self):
        app=make_app()
        app.set_mortar((1000,1000))
        app.add_target((1400,1000))
        app.add_target((1000,1500))
        app.save.reset_mock()
        camera=(app.viewport.cx,app.viewport.cy,app.viewport.scale)
        x,y=app.screen_position(app.plan.mortar)
        app.press(SimpleNamespace(x=x,y=y))
        app.motion(SimpleNamespace(x=x+10,y=y))
        app.motion(SimpleNamespace(x=x+20,y=y+5))
        app.save.assert_not_called()
        self.assertNotEqual(app.plan.mortar,(1000,1000))
        self.assertNotEqual(app.solutions[1]['distance'],400)
        self.assertNotEqual(app.solutions[2]['distance'],500)
        app.release(SimpleNamespace(x=x+20,y=y+5))
        app.save.assert_called_once()
        self.assertEqual(camera,(app.viewport.cx,app.viewport.cy,app.viewport.scale))
        self.assertEqual([t['position'] for t in app.plan.targets],[(1400,1000),(1000,1500)])

    def test_target_drag_preserves_grab_offset_other_targets_and_numbering(self):
        app=make_app()
        app.set_mortar((1000,1000))
        app.add_target((1400,1000))
        app.add_target((1000,1500))
        x,y=app.screen_position((1400,1000))
        app.press(SimpleNamespace(x=x+6,y=y+3))
        self.assertEqual(app.plan.active_id,1)
        self.assertEqual(app.plan.targets[0]['position'],(1400,1000))
        app.motion(SimpleNamespace(x=x+7,y=y+3))
        app.release(SimpleNamespace(x=x+7,y=y+3))
        new_screen=app.screen_position(app.plan.targets[0]['position'])
        np.testing.assert_allclose(new_screen,(x+1,y),atol=1e-7)
        self.assertEqual(app.plan.targets[1],{'id':2,'position':(1000,1500)})
        self.assertEqual(app.plan.mortar,(1000,1000))

    def test_drag_clamps_to_map_and_right_drag_on_marker_only_pans(self):
        app=make_app()
        app.set_mortar((1000,1000))
        app.add_target((1400,1000))
        x,y=app.screen_position((1400,1000))
        app.press(SimpleNamespace(x=x,y=y))
        app.motion(SimpleNamespace(x=50000,y=-50000))
        app.release(SimpleNamespace(x=50000,y=-50000))
        self.assertEqual(app.plan.targets[0]['position'],(2000,0))
        x,y=app.screen_position(app.plan.mortar)
        app.pan_press(SimpleNamespace(x=x,y=y))
        app.motion(SimpleNamespace(x=x+30,y=y+10))
        app.release(SimpleNamespace(x=x+30,y=y+10))
        self.assertEqual(app.plan.mortar,(1000,1000))
        self.assertEqual(app.plan.targets[0]['position'],(2000,0))


if __name__=='__main__': unittest.main()
