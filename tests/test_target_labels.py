import unittest

from target_labels import grid_label, target_labels


class TargetLabelTests(unittest.TestCase):
    def test_targets_use_map_grid_codes_instead_of_global_sequence(self):
        targets = [
            {'id': 41, 'position': (1400, 1000)},
            {'id': 99, 'position': (1000, 1500)},
        ]
        labels = target_labels(targets, {'slug': 'test', 'grid': {'cell': 300}})
        self.assertEqual(labels, {41: 'E4-6-7', 99: 'D6-8-7'})

    def test_targets_in_the_same_grid_get_a_local_suffix(self):
        meta = {'slug': 'test', 'grid': {'cell': 300}}
        targets = [
            {'id': 1, 'position': (1000, 1000)},
            {'id': 2, 'position': (1010, 1010)},
            {'id': 3, 'position': (1000, 1500)},
        ]
        self.assertEqual(target_labels(targets, meta), {
            1: 'D4-5-7', 2: 'D4-5-7·2', 3: 'D6-8-7',
        })

    def test_missing_map_metadata_does_not_fall_back_to_global_numbers(self):
        self.assertEqual(grid_label((1400, 1000), None), '—')
        self.assertEqual(target_labels([{'id': 8, 'position': (1, 2)}], None), {8: '—'})


if __name__ == '__main__':
    unittest.main()
