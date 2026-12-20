import queue
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import numpy as np

from core import DEFAULT_URL, parse_url
from mapcaption import MapHint, detect_caption, parse_caption
from test_targets import make_app, Value
from ui import App


MAPS = [
    dict(slug='tallil', name='Tallil Outskirts', cn='塔利尔郊区', w=4680,h=4680),
    dict(slug='narva', name='Narva', cn='纳尔瓦', w=2000,h=2000),
]


class CaptionTests(unittest.TestCase):
    def test_titles(self):
        for title in ['TaIIiI lnvasion V2 CL','Tallil_Invasion_v2_CL','塔 利 尔 郊 区 入 侵 v2']:
            self.assertEqual(parse_caption([title], MAPS), MapHint('tallil','v2'))
        self.assertEqual(parse_caption(['Narva RAAS','Squad v9.2.1'], MAPS), MapHint('narva'))
        self.assertEqual(parse_caption(['Narva RAAS vl'], MAPS), MapHint('narva','v1'))
        self.assertIsNone(parse_caption(['Squad v9.2.1'], MAPS))
        self.assertIsNone(parse_caption(['Narva','Tallil'], MAPS))

    def test_detect_caption_uses_bundled_ocr_text(self):
        image = np.zeros((100, 100, 3), dtype=np.uint8)
        with patch('mapcaption._bundled_reader', return_value=['300m', 'Tallil Outskirts Invasion v2']) as reader:
            self.assertEqual(detect_caption(image, MAPS), MapHint('tallil', 'v2'))
        reader.assert_called_once()
        self.assertEqual(reader.call_args.args[0].shape, (22, 52, 3))

    def setUp(self):
        app = self.app = make_app()
        app.maps = MAPS
        app.map_options = {m['name']:m['slug'] for m in MAPS}
        app.map_choice = Value('Tallil Outskirts')
        app.root = Mock()
        app.events = queue.Queue()
        app.generation = app.map_generation = 12
        app.closed = False
        app.busy = True
        app.set_mortar((75,120))
        app.add_target((300,400))
        app.bundle = Mock(return_value=(MAPS[1],object(),None,None))
        app.apply_map = Mock(side_effect=lambda bundle: setattr(app,'meta',bundle[0]))
        app.fit_region = Mock()

    def simulate(self, hint, accept=False, bad_terrain=False):
        app = self.app
        with patch('ui.messagebox.askyesno', return_value=accept) as prompt, \
             patch('ui.threading.Thread') as worker, patch('ui.register') as register, \
             patch('ui.map_view_bounds'), patch('ui.reference_bounds'):
            if bad_terrain:
                register.side_effect = ValueError('terrain mismatch')
            worker.side_effect = lambda target, daemon: Mock(start=target)
            app.events.put(('caption',12,(object(),hint,True)))
            app.poll()
            return prompt

    def test_first_match_automatically_selects_only_if_no_previous_selection(self):
        self.app.map_selected = False
        self.simulate(MapHint('narva')).assert_not_called()
        self.assertEqual(parse_url(self.app.url)[1]['map'],'narva')
        self.assertTrue(self.app.map_selected)
        self.assertIsNone(self.app.plan.mortar)
        self.app.fit_region.assert_called_once()

    def test_declining_does_not_even_download_the_new_map(self):
        app = self.app
        before = app.plan.export()
        self.simulate(MapHint('narva','v2')).assert_called_once()
        self.assertEqual(app.url,DEFAULT_URL)
        self.assertEqual(app.plan.export(),before)
        app.bundle.assert_not_called()
        app.fit_region.assert_not_called()
        self.assertFalse(app.busy)

    def test_no_switch_if_terrain_fails_after_acceptance(self):
        self.simulate(MapHint('narva'), True, True).assert_called_once()
        self.assertEqual(self.app.url,DEFAULT_URL)
        self.app.apply_map.assert_not_called()

    def test_same_map_needs_no_prompt(self):
        self.app.bundle.return_value = (MAPS[0],object(),None,None)
        self.simulate(MapHint('tallil','v5')).assert_not_called()
        self.app.fit_region.assert_called_once()
        self.assertEqual(self.app.plan.mortar,(75,120))

    def test_selected_map_points_are_cleared_when_switching_maps(self):
        app = self.app
        with TemporaryDirectory() as directory, patch('ui.HOME',Path(directory)):
            App.load_url(app)
            self.assertFalse(app.map_selected)
            app.map_selected = True
            self.simulate(MapHint('narva'), True).assert_called_once()
            self.assertEqual(app.map_choice.get(),'Narva')
            App.save(app)
            app.other_plans = {}
            app.url = App.load_url(app)
            self.assertTrue(app.map_selected)
            app.plan = App.load_plan(app)
            app.switch_map('tallil')
            self.assertIsNone(app.plan.mortar)
            self.assertEqual(app.plan.targets, [])
