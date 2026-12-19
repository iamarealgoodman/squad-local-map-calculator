import unittest
from pathlib import Path
import cv2
import numpy as np

from core import (DEFAULT_URL, MapStore, build_url, parse_url,
                  position_from_url, register, map_view_bounds)


class UrlTests(unittest.TestCase):
    def test_link_roundtrip_preserves_weapon_layer_and_options(self):
        url = build_url(DEFAULT_URL + '&fine=1&custom=hello%20world', (1234.56, 789.04), (4000.2, 10.8))
        _, params = parse_url(url)
        self.assertEqual(params['layer'], 'Tallil_Invasion_v2_CL')
        self.assertEqual(params['w'], 'Mortar')
        self.assertEqual(params['custom'], 'hello world')
        self.assertEqual(params['fine'], '1')
        self.assertEqual(position_from_url(url, 'm'), (1234.6, 789.0))
        self.assertEqual(position_from_url(url, 't'), (4000.2, 10.8))

    def test_rejects_wrong_site_and_missing_map(self):
        for url in ('https://example.com/#/tools/mortar?map=tallil',
                    'https://www.squad.wiki/#/tools/mortar'):
            with self.assertRaises(ValueError):
                parse_url(url)


class RegistrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.meta, cls.reference = MapStore(Path(__file__).resolve().parents[1] / '.cache').reference(DEFAULT_URL)

    def test_real_map_crop_scale_and_marker_occlusion(self):
        reference = self.reference
        x0, y0, width, height = 1200, 950, 1800, 1650
        crop = reference[y0:y0 + height, x0:x0 + width]
        screen = cv2.resize(crop, (1000, 917))
        for x in range(80, 1000, 140):
            cv2.line(screen, (x, 0), (x, 916), (110, 110, 110), 1)
        for x, y in [(240, 220), (720, 650), (520, 420)]:
            cv2.circle(screen, (x, y), 14, (30, 230, 70), -1)
        screen = cv2.convertScaleAbs(screen, alpha=.85, beta=12)
        result = register(screen, reference, (self.meta['w'], self.meta['h']))
        self.assertGreaterEqual(result.inliers, 20)
        rw, rh = reference.shape[1], reference.shape[0]
        for x, y in [(300, 300), (700, 600)]:
            point = result.point(x, y)
            expected = ((x0 + x * width / 1000) / rw * self.meta['w'],
                        (y0 + y * height / 917) / rh * self.meta['h'])
            self.assertLess(np.linalg.norm(np.array(point) - expected), 3.)
        print(f'\nTallil synthetic screenshot: {result.inliers}/{result.matches} inliers; '
              f'median residual {result.error_pixels:.3f} reference pixels')

    def test_unrelated_screenshot_is_rejected(self):
        rng = np.random.default_rng(1337)
        noise = rng.integers(0, 255, (750, 1000, 3), dtype=np.uint8)
        with self.assertRaises(ValueError):
            register(noise, self.reference, (self.meta['w'], self.meta['h']))

    def test_automatic_crop_removes_game_menus_and_retains_terrain(self):
        terrain = cv2.resize(self.reference[950:2600, 1200:2850], (800, 800))
        screen = np.full((1080, 1920, 3), 95, np.uint8)
        for y in range(80, 950, 65):
            cv2.putText(screen, 'Squad / Deployment / 12345', (40, y),
                        cv2.FONT_HERSHEY_SIMPLEX, .9, (230, 230, 230), 2)
        terrain = cv2.convertScaleAbs(terrain, alpha=.85, beta=15)
        for x in range(100, 800, 150):
            cv2.line(terrain, (x, 0), (x, 799), (55, 55, 55), 2)
        screen[160:960, 1050:1850] = terrain
        result = register(screen, self.reference, (self.meta['w'], self.meta['h']))
        bounds = map_view_bounds(screen, self.reference, result)
        for actual, expected in zip(bounds, (1050, 160, 1850, 960)):
            self.assertLess(abs(actual - expected), 30, (bounds, 'must crop the map panel'))
        point = result.point(1450, 560)
        expected = ((1200 + 825) / self.reference.shape[1] * self.meta['w'],
                    (950 + 825) / self.reference.shape[0] * self.meta['h'])
        self.assertLess(np.linalg.norm(np.array(point) - expected), 3.)
        print(f'\nAuto map crop: {bounds}; expected (1050, 160, 1850, 960)')


if __name__ == '__main__':
    unittest.main()
