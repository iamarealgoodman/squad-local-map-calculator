import json
from copy import deepcopy
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from ballistics import load_weapons
from core import MapStore
from data_updates import compare_catalogs
from following import MapFollower, resolve_map
from ui import App


class OnlineTests(unittest.TestCase):
    def test_follow_configuration_survives_restart_and_explicit_stop_clears_it(self):
        def make_app():
            app=App.__new__(App)
            app.follower=MapFollower(Mock())
            app.follower.start=Mock(side_effect=lambda *_: setattr(app.follower,'active',True))
            app.follow_kind=app.follow_id=None
            app.pending_follow=App.load_follow_config()
            app.follow_name=Mock()
            app.follow_status=Mock()
            app.server_query=Mock(get=Mock(return_value='search'))
            app.server_results=[]
            app.room_code=Mock()
            app.render_follow_status=Mock()
            app.populate_server_table=Mock()
            return app

        with TemporaryDirectory() as directory, patch('ui.HOME',Path(directory)):
            app=make_app()
            app.start_follow('server','server-id','Test server')
            reopened=make_app()
            reopened.restore_follow()
            reopened.follower.start.assert_called_once_with('server','server-id')
            self.assertEqual(reopened.server_results[0]['id'],'server-id')
            self.assertIsNone(reopened.pending_follow)
            reopened.stop_follow()
            self.assertIsNone(App.load_follow_config())
            app=make_app()
            app.start_follow('room','abc234','房间 abc234')
            reopened=make_app()
            reopened.restore_follow()
            reopened.room_code.set.assert_called_once_with('abc234')
            reopened.follower.start.assert_called_once_with('room','abc234')

    def test_layer_alias_resolution(self):
        maps = MapStore(Path(__file__).resolve().parents[1] / '.cache').catalog()
        for layer, slug in [('Mutaha_Invasion_v1', 'mutaha'),
                            ('OskilRiver_RAAS_v1', 'oskil'),
                            ('JensensRange_BAF-IMF', 'jensen'),
                            ('PacificProvingGrounds_RAAS_v1', 'pacific')]:
            self.assertEqual(resolve_map(maps, layer), slug)
        self.assertIsNone(resolve_map(maps, 'UnknownMod_RAAS'))

    def test_server_favorites_toggle_and_persist_across_restart(self):
        with TemporaryDirectory() as directory, patch('ui.HOME', Path(directory)):
            app = App.__new__(App)
            app.status = Mock()
            app.favorite_servers = []
            self.assertTrue(app.toggle_favorite({'id': 'a', 'name': 'Alpha', 'map': 'Narva_RAAS_v1',
                                                'players': 10, 'max': 100}))
            self.assertTrue(app.toggle_favorite({'id': 'b', 'name': 'Beta'}))
            self.assertFalse(app.toggle_favorite({'id': 'a'}))
            self.assertEqual([item['id'] for item in app.favorite_servers], ['b'])
            self.assertEqual(App.load_favorites()[0]['name'], 'Beta')
            reopened = App.__new__(App)
            reopened.status = Mock()
            reopened.favorite_servers = App.load_favorites()
            self.assertFalse(reopened.toggle_favorite({'id': 'b'}))
            self.assertEqual(App.load_favorites(), [])

    def test_favorite_status_updates_details_and_saves(self):
        with TemporaryDirectory() as directory, patch('ui.HOME', Path(directory)):
            app = App.__new__(App)
            app.status = Mock()
            app.follow_window = None
            app.favorite_servers = [{'id': 'a', 'name': 'Old', 'map': '', 'players': '?', 'max': '?'}]
            app.favorite_errors = {}
            app.favorite_status = Mock()
            app.apply_favorite_status('favorite_status', ('a', {
                'name': 'New', 'map': 'Tallil_RAAS_v1', 'players': 12, 'max': 100}))
            self.assertEqual(app.favorite_servers[0]['name'], 'New')
            self.assertEqual(app.favorite_servers[0]['map'], 'Tallil_RAAS_v1')
            self.assertEqual(app.favorite_servers[0]['players'], 12)
            self.assertEqual(App.load_favorites()[0]['map'], 'Tallil_RAAS_v1')
            app.apply_favorite_status('favorite_error', ('a', 'timeout'))
            self.assertIn('无法连接', app.favorite_status.set.call_args[0][0])

    def test_refresh_favorites_collects_live_state_and_errors(self):
        with TemporaryDirectory() as directory, patch('ui.HOME', Path(directory)):
            app = App.__new__(App)
            app.status = Mock()
            app.events = __import__('queue').Queue()
            app.favorite_servers = [{'id': 'a', 'name': 'A', 'map': '', 'players': '?', 'max': '?'},
                                    {'id': 'b', 'name': 'B', 'map': '', 'players': '?', 'max': '?'}]
            app.favorite_errors = {}
            app.favorite_generation = 0
            app.favorite_status = Mock()

            def state(identifier):
                if identifier == 'a':
                    return {'name': 'Alpha', 'map': 'Narva_RAAS_v1', 'players': 3, 'max': 100}
                raise OSError('offline')

            class InlineThread:
                def __init__(self, target, args=(), daemon=None):
                    self.target, self.args = target, args

                def start(self):
                    self.target(*self.args)

            with patch('ui.MapFollower.server_state', side_effect=state), \
                 patch('ui.threading.Thread', InlineThread):
                app.refresh_favorite_servers()
            events = [app.events.get_nowait(), app.events.get_nowait()]
            self.assertEqual({event[0] for event in events}, {'favorite_status', 'favorite_error'})
            for kind, token, data in events:
                self.assertEqual(token, app.favorite_generation)
                app.apply_favorite_status(kind, data)
            self.assertEqual(app.favorite_servers[0]['players'], 3)
            self.assertEqual(list(app.favorite_errors), ['b'])
            self.assertIn('1 台暂时无法连接', app.favorite_status.set.call_args[0][0])

    def test_server_row_marks_favorite_and_active(self):
        row = App.server_row({'id': 'x', 'name': 'Server', 'map': 'Narva',
                              'players': 5, 'max': 50}, False, True)
        self.assertEqual(row[0], '★ Server')
        self.assertEqual(row[2], '5/50')
        row = App.server_row({'name': 'Server'}, True, True)
        self.assertEqual(row[0], '正在跟服 · ★ Server')

    def test_room_follow_reads_map_changes_and_leaves(self):
        stop = threading.Event()
        emit = Mock()
        follower = MapFollower(emit)
        calls = []

        def response(path, body=None):
            calls.append((path, body))
            if body:
                return {}
            if '/poll?' not in path:
                return {'state': {'map': 'narva', 'layer': 'Narva_RAAS_v1'}, 'seq': 1}
            if 'since=1&' in path:
                return {'evs': [{'kind': 'state', 'data': {'map': 'tallil', 'layer': 'Tallil_RAAS_v1',
                                                           'mortar': {'x': 1, 'y': 2}}}], 'seq': 2}
            stop.set()
            return {'seq': 2}

        with patch('following.request', side_effect=response):
            follower.room_loop('abc234', 'Test local', stop, emit)
        updates = [call.args[1] for call in emit.call_args_list if call.args[0] == 'follow_map']
        self.assertEqual(updates, [('房间 abc234','Narva_RAAS_v1','narva'),
                                   ('房间 abc234','Tallil_RAAS_v1','tallil')])
        self.assertEqual(calls[-1][1]['kind'], 'leave')
        self.assertEqual(sum(body is not None for _, body in calls), 1)

    def test_snapshot_survives_restart_without_network(self):
        cache = Path(__file__).resolve().parents[1] / '.cache'
        with TemporaryDirectory() as directory:
            fresh = MapStore(directory)
            fresh.index = json.loads((cache / 'index.json').read_bytes())
            fresh.index['build'] = 'next-build'
            weapons = json.loads((cache / 'weapons.json').read_bytes())
            weapons[0]['shells'][0]['velocity'] = 111
            fresh.weapon_data = weapons
            fresh.update_report = {'maps': [], 'weapons': [{'title': 'Mortar', 'kind': '修改', 'details': []}],
                                   'catalog': [], 'old_build': 'old-build', 'new_build': 'next-build'}
            fresh.commit_snapshot()
            with patch('core.fetch', side_effect=OSError('offline')), \
                 patch('ballistics.fetch', side_effect=OSError('offline')):
                reopened = MapStore(directory)
                self.assertTrue(reopened.catalog())
                self.assertEqual(reopened.index['build'], 'next-build')
                self.assertEqual(load_weapons(reopened)[0]['shells'][0]['velocity'], 111)
                self.assertEqual(reopened.update_report, fresh.update_report)

    def test_update_report_identifies_map_resources_and_individual_weapon_shells(self):
        old_index = {'build': 'old', 'maps': [
            {'slug': 'one', 'cn': '地图一', 'name': 'One', 'height16': {'v': '1'}},
            {'slug': 'two', 'name': 'Two'}]}
        new_index = deepcopy(old_index)
        new_index['build'] = 'new'
        new_index['maps'][0]['height16']['v'] = '2'
        new_index['maps'][1] = {'slug': 'three', 'name': 'Three'}
        old_weapons = [{'name': 'Mortar', 'shells': [{'name': 'default', 'velocity': 110, 'moa': 50}]},
                       {'name': 'Mortar', 'mod': 'mod', 'shells': [{'name': 'default', 'velocity': 100}]}]
        new_weapons = deepcopy(old_weapons)
        new_weapons[0]['shells'][0].update(velocity=120, moa=40)
        new_weapons[0]['shells'].append({'name': 'smoke', 'velocity': 100})
        report = compare_catalogs(old_index, new_index, old_weapons, new_weapons, {'Mortar':'迫击炮'})
        self.assertCountEqual([record['kind'] for record in report['maps']], ['新增', '移除', '修改'])
        self.assertIn('高精度高度图版本：1 → 2', report['maps'][0]['details'])
        self.assertEqual(len(report['weapons']),1)
        details = '\n'.join(report['weapons'][0]['details'])
        self.assertIn('炮弹初速（米/秒）：110 → 120', details)
        self.assertIn('散布角（角分）：50 → 40', details)
        self.assertIn('弹种 smoke · 新增', details)
        self.assertIn('索引版本：old → new', report['catalog'])
