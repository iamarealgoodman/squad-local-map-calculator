from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import cv2
import numpy as np

from ballistics import load_height
from core import MapStore
from data_sources import DATA_SOURCES


class FakeStore:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.index = {'build': 'test'}

    def resource_urls(self, relative):
        return []


def cache_png(store, relative, version, values):
    success, encoded = cv2.imencode('.png', np.asarray(values, dtype=np.uint16))
    if not success:
        raise AssertionError('无法生成测试高度图')
    path = store.directory / f"{relative.replace('/', '_')}-{version}"
    path.write_bytes(encoded.tobytes())


class HeightSourceTests(unittest.TestCase):
    def metadata(self):
        return {
            'slug': 'map',
            'bounds': [0, 200, 0, 200],
            'height16': {
                'bounds': [0, 2, 0, 2],
                'mpu': .1,
                'hmin': 0,
                'zOff': 10,
                'sem': 'topmost',
                'v': 'v1',
                'g1': {
                    'rows': 2, 'cols': 2, 'res': 1,
                    'tiles': [{'f': 'h16/1m/tile.png', 'r': 2, 'c': 2, 'ro': 0, 'co': 0}],
                },
                'g2': {
                    'rows': 1, 'cols': 1, 'res': 2,
                    'tiles': [{'f': 'h16/2m/tile.png', 'r': 1, 'c': 1, 'ro': 0, 'co': 0}],
                },
            },
        }

    def test_one_metre_grid_is_preferred_when_both_are_cached(self):
        with TemporaryDirectory() as directory:
            store = FakeStore(directory)
            cache_png(store, 'map/h16/1m/tile.png', 'v1', [[1, 2], [3, 4]])
            cache_png(store, 'map/h16/2m/tile.png', 'v1', [[9]])
            updates = []

            height = load_height(
                store, self.metadata(),
                progress=lambda message, done, total: updates.append((message, done, total)))

            self.assertEqual(height.description, '1米高精度高度（含建筑顶）')
            self.assertAlmostEqual(height.at(0, 0), 10.1)
            self.assertAlmostEqual(height.at(2, 2), 10.4)
            self.assertTrue(any(done == total == 1 for _, done, total in updates))

    def test_two_metre_grid_is_used_when_one_metre_tile_is_unavailable(self):
        with TemporaryDirectory() as directory:
            store = FakeStore(directory)
            cache_png(store, 'map/h16/2m/tile.png', 'v1', [[9]])

            height = load_height(store, self.metadata())

            self.assertEqual(height.description, '2米高精度高度（含建筑顶）')
            self.assertAlmostEqual(height.at(0, 0), 10.9)

    def test_first_source_is_gitee_and_old_catalog_source_does_not_override_order(self):
        self.assertEqual(DATA_SOURCES[0]['label'], 'Gitee 数据仓库')
        self.assertEqual([source['kind'] for source in DATA_SOURCES], ['owned', 'owned', 'community'])
        with TemporaryDirectory() as directory:
            store = MapStore(directory)
            store.catalog_source = DATA_SOURCES[1]
            urls = store.resource_urls('mutaha/base.png')
            self.assertIn('gitee.com', urls[0])
            self.assertIn('raw.githubusercontent.com', urls[1])
            self.assertIn('squad.wiki', urls[2])


if __name__ == '__main__':
    unittest.main()
