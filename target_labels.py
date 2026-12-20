"""Human-readable map grid labels for targets."""
from grid_coords import grid_offset, keypad_coordinate


def grid_label(position, meta):
    """Return the two-level keypad code for a map position."""
    if not meta or not position or len(position) < 2:
        return '—'
    cell = float((meta.get('grid') or {}).get('cell', 300))
    offset_x, offset_y = grid_offset(meta.get('slug'))
    return keypad_coordinate(float(position[0]), float(position[1]), cell=cell,
                             offset_x=offset_x, offset_y=offset_y) or '—'


def target_labels(targets, meta):
    """Map stable internal target ids to grid codes, disambiguating collisions."""
    labels = {}
    occurrences = {}
    for target in targets:
        code = grid_label(target.get('position'), meta)
        occurrences[code] = occurrences.get(code, 0) + 1
        occurrence = occurrences[code]
        labels[target['id']] = code if occurrence == 1 else f'{code}·{occurrence}'
    return labels
