from copy import deepcopy
import json
from pathlib import Path
import unittest

import numpy as np

from ballistics import (HeightField, effective_velocity, range_limits, solve,
                        supported_weapons, terrain_reach)
from data_updates import compare_catalogs
from ui import App, W_NAMES


ROOT = Path(__file__).resolve().parents[1]


def original_weapons():
    raw = json.loads((ROOT / '.cache' / 'weapons.json').read_bytes())
    return {weapon['name']: weapon for weapon in supported_weapons(raw)}


class RocketTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.weapons = original_weapons()

    def test_all_original_weapons_include_both_rocket_pods(self):
        self.assertCountEqual(self.weapons, [
            'Mortar', 'UB-32', 'HellCannon', 'Tech.Mortar', 'Tech.UB-32',
            'BM-21Grad', 'M1064M121', 'Mk19', 'BTR4-AGS'])
        self.assertEqual(W_NAMES['UB-32'], 'UB-32火箭巢')
        self.assertEqual(W_NAMES['Tech.UB-32'], '皮卡UB-32火箭巢')
        options = {W_NAMES.get(weapon['name'], weapon['name']): weapon
                   for weapon in self.weapons.values()}
        self.assertEqual(len(options), len(self.weapons))
        self.assertEqual(options['UB-32火箭巢']['name'], 'UB-32')
        self.assertEqual(options['皮卡UB-32火箭巢']['name'], 'Tech.UB-32')

    def test_invalid_deceleration_is_rejected(self):
        weapons = deepcopy(list(self.weapons.values()))
        rocket = next(weapon for weapon in weapons if weapon['name'] == 'UB-32')
        rocket['deceleration'] = 200
        with self.assertRaises(ValueError):
            supported_weapons(weapons)

    def test_supported_rocket_is_not_labelled_unsupported_in_data_changes(self):
        old = deepcopy(self.weapons['UB-32'])
        new = deepcopy(old)
        new['deceleration'] = 49
        report = compare_catalogs({'build': 'old', 'maps': []}, {'build': 'new', 'maps': []},
                                  [old], [new], W_NAMES)
        self.assertEqual(report['weapons'][0]['title'], 'UB-32火箭巢')
        self.assertNotIn('暂不支持', report['weapons'][0]['title'])

    def test_effective_velocity_matches_squadcalc(self):
        weapon, shell = self.weapons['UB-32'], self.weapons['UB-32']['shells'][0]
        expected = {
            100: 283.77223398316204,
            250: 260.8835008437366,
            500: 225.83426132260587,
            501: 249.87531172069828,
            750: 230.76923076923077,
            1000: 222.22222222222223,
            1500: 214.28571428571428,
            2200: 209.52380952380952,
        }
        for distance, speed in expected.items():
            with self.subTest(distance=distance):
                self.assertAlmostEqual(effective_velocity(weapon, shell, distance), speed, places=11)
        vector = effective_velocity(weapon, shell, np.array(list(expected)))
        np.testing.assert_allclose(vector, list(expected.values()), rtol=0, atol=1e-11)

    def test_rocket_solutions_match_community_reference(self):
        references = {
            'UB-32': [
                # distance, dz, elevation°, time of flight s
                (100, 0, 0.12290492371290097, 0.35239610538544913),
                (400, 20, 6.654079989195464, 1.6818599393872211),
                (600, -30, 2.8891412361776667, 2.5031817249981625),
                (1000, 0, 11.607139583539858, 4.59394532828285),
                (1500, 50, 22.018024327137052, 7.550703267693452),
                (2000, -100, 26.65973554240399, 10.630120828154023),
            ],
            'Tech.UB-32': [
                (100, 0, -0.736379279805307, 0.3524244009788315),
                (400, 20, 6.438639939637369, 1.6811343794536537),
                (600, -30, 2.744800735708188, 2.5028714540325643),
                (1000, 0, 11.517374569644003, 4.592473108317639),
                (1500, 50, 21.95163170837846, 7.54717174982032),
                (2000, -100, 26.598134831674713, 10.624392025428037),
            ],
        }
        for name, cases in references.items():
            weapon = self.weapons[name]
            shell = weapon['shells'][0]
            for distance, dz, elevation, flight in cases:
                with self.subTest(weapon=name, distance=distance, dz=dz):
                    result = solve(weapon, shell, (0, 0), (distance, 0),
                                   100, 100 + dz)
                    self.assertEqual(result['bearing'], 90)
                    self.assertAlmostEqual(result['distance'], distance)
                    self.assertAlmostEqual(result['elevation'], elevation, places=11)
                    self.assertAlmostEqual(result['tof'], flight, places=11)

        result = solve(self.weapons['UB-32'], self.weapons['UB-32']['shells'][0],
                       (0, 0), (1000, 0), 100, 100)
        self.assertAlmostEqual(result['spread_h'], 88.97527049525026, places=10)
        self.assertAlmostEqual(result['spread_v'], 404.4503216378287, places=10)

    def test_short_high_target_uses_same_descending_flight_root_as_community(self):
        weapon = self.weapons['UB-32']
        result = solve(weapon, weapon['shells'][0], (0, 0), (13, 0), 0, 10)
        self.assertAlmostEqual(result['elevation'], 34.77735275955036, places=10)
        self.assertAlmostEqual(result['tof'], 17.31754278026276, places=9)
        self.assertAlmostEqual(result['spread_h'], 449.53851511430656, places=7)
        self.assertAlmostEqual(result['spread_v'], 276.1474455832081, places=8)

        mk19 = self.weapons['Mk19']
        result = solve(mk19, mk19['shells'][0], (0, 0), (56, 0), 0, 30)
        self.assertAlmostEqual(result['elevation'], 24.218085463584284, places=10)
        self.assertAlmostEqual(result['tof'], 19.758885095312795, places=9)

    def test_displayed_angle_uses_the_same_unit_and_precision_as_community(self):
        rocket = self.weapons['UB-32']
        result = solve(rocket, rocket['shells'][0], (0, 0), (1000, 0), 0, 0)
        self.assertEqual(App.angle_text(result, rocket), '11.6°')
        mortar = self.weapons['Mortar']
        result = solve(mortar, mortar['shells'][0], (0, 0), (1000, 0), 0, 0)
        self.assertEqual(App.angle_text(result, mortar), '1121 密位')
        ags = self.weapons['BTR4-AGS']
        self.assertEqual(App.angle_text({'elevation': 12.236600000300884}, ags), '12°14′')
        self.assertEqual(App.angle_text({'elevation': -1.2}, ags), '-2°48′')

    def test_rocket_range_and_terrain_boundary_use_decelerating_speed(self):
        flat = HeightField(np.full((2, 2), 100.0), (0, 12000, 0, 12000), 1, 0, 'flat')
        mortar = (6000, 6000)
        for name in ('UB-32', 'Tech.UB-32'):
            weapon = self.weapons[name]
            shell = weapon['shells'][0]
            with self.subTest(weapon=name):
                minimum, maximum = range_limits(weapon, shell)
                self.assertGreaterEqual(minimum, 0)
                self.assertGreater(maximum, 2000)
                self.assertLess(maximum, 2300)
                boundary, terrain_maximum = terrain_reach(
                    weapon, shell, flat, mortar, bounds=(0, 12000, 0, 12000))
                self.assertEqual(boundary.shape, (180, 2))
                distances = np.linalg.norm(boundary - np.array(mortar), axis=1)
                self.assertGreater(distances.min(), 2000)
                self.assertAlmostEqual(terrain_maximum, distances.max())
                for point in boundary[::15]:
                    solve(weapon, shell, mortar, tuple(point),
                          flat.at(*mortar), flat.at(*point))


if __name__ == '__main__':
    unittest.main()
