"""Squad's 300-metre grid and nested numeric-keypad coordinates."""
import json
import math
import re
from pathlib import Path


def load_calibrations(path=None):
    """Load per-map raster and grid corrections."""
    path = Path(path) if path is not None else Path(__file__).with_name('grid_calibration.json')
    try:
        data = json.loads(path.read_text('utf-8'))
        maps = data.get('maps', {})
        result = {}
        for slug, value in maps.items():
            x, y = float(value['x']), float(value['y'])
            if not (math.isfinite(x) and math.isfinite(y)) or max(abs(x), abs(y)) >= 300:
                continue
            roll_x = int(value.get('roll_x', 0))
            if roll_x != value.get('roll_x', 0) or abs(roll_x) > 4096:
                continue
            legacy_shift = float(value.get('legacy_shift', 0.0))
            if not math.isfinite(legacy_shift) or abs(legacy_shift) >= 300:
                continue
            legacy_width = float(value.get('legacy_width', 0.0))
            if not math.isfinite(legacy_width) or legacy_width <= 0 or legacy_width > 50000:
                continue
            source_sha256 = str(value.get('source_sha256', '')).upper()
            if source_sha256 and not re.fullmatch('[0-9A-F]{64}', source_sha256):
                continue
            result[str(slug)] = {'x': x, 'y': y, 'roll_x': roll_x,
                                 'legacy_shift': legacy_shift,
                                 'legacy_width': legacy_width,
                                 'source_sha256': source_sha256}
        return result
    except (OSError, ValueError, TypeError, KeyError):
        return {}


MAP_CALIBRATIONS = load_calibrations()


def grid_offset(slug):
    """Return the in-game grid origin offset for a map, or zero if uncalibrated."""
    value = MAP_CALIBRATIONS.get(str(slug or ''), {})
    return value.get('x', 0.0), value.get('y', 0.0)


def base_roll_x(slug):
    """Return pixels that must be moved from the right edge back to the left."""
    return MAP_CALIBRATIONS.get(str(slug or ''), {}).get('roll_x', 0)


def legacy_coordinate_shift(slug):
    """Horizontal shift for points saved before a bitmap wrap was repaired."""
    return MAP_CALIBRATIONS.get(str(slug or ''), {}).get('legacy_shift', 0.0)


def legacy_coordinate_width(slug):
    """Map width used when migrating legacy wrap-around coordinates."""
    return MAP_CALIBRATIONS.get(str(slug or ''), {}).get('legacy_width', 0.0)


def calibration_source_sha256(slug):
    """Return the source bitmap digest for which a calibration was measured."""
    return MAP_CALIBRATIONS.get(str(slug or ''), {}).get('source_sha256', '')


def column_name(index):
    name = ''
    while index >= 0:
        index, remainder = divmod(index, 26)
        name = chr(ord('A') + remainder) + name
        index -= 1
    return name


def keypad_coordinate(x, y, cell=300, depth=2, offset_x=0.0, offset_y=0.0):
    x += offset_x
    y += offset_y
    if x < 0 or y < 0:
        return ''
    column, local_x = divmod(x, cell)
    row, local_y = divmod(y, cell)
    result = f'{column_name(int(column))}{int(row)+1}'
    for _ in range(depth):
        cell /= 3
        col = min(2, int(local_x / cell))
        row = min(2, int(local_y / cell))
        result += f'-{(2-row)*3+col+1}'
        local_x -= col * cell
        local_y -= row * cell
    return result


def keypad_digit(column, row):
    return (2 - row % 3) * 3 + column % 3 + 1


def grid_levels(cell, pixels_per_metre):
    levels = [cell]
    if cell/3 * pixels_per_metre >= 22:
        levels.append(cell/3)
        if cell/9 * pixels_per_metre >= 26:
            levels.append(cell/9)
    return levels


def scale_bar_levels(cell, pixels_per_metre, max_pixels=300):
    levels = grid_levels(cell, pixels_per_metre)
    fitting = [step for step in levels if step * pixels_per_metre <= max_pixels]
    return fitting or [levels[-1]]


def grid_extent(width, height, cell=300):
    return (max(1, math.ceil((width-.01)/cell))*cell,
            max(1, math.ceil((height-.01)/cell))*cell)


def visible_lines(origin, scale, length, step, lower, upper, skip_major=False, offset=0.0):
    """Yield screen positions for native grid lines inside the map."""
    epsilon = 1e-8
    first = max(0, math.ceil((offset-epsilon)/step),
                math.ceil(((lower-origin)/scale+offset-epsilon)/step))
    last = min(math.floor((length+offset+epsilon)/step),
               math.floor(((upper-origin)/scale+offset+epsilon)/step))
    for index in range(first, last+1):
        if not skip_major or index % 3:
            yield origin + (index*step-offset)*scale


def visible_cells(origin, scale, length, viewport_size, cell, offset=0.0):
    count = max(1, math.ceil((length+offset-1e-8)/cell))
    first = max(0, math.floor((-origin/scale+offset)/(cell)))
    last = min(count-1, math.floor(((viewport_size-origin)/scale+offset)/cell))
    for index in range(first, last+1):
        native_left = index*cell-offset
        native_right = (index+1)*cell-offset
        cell_left = origin + native_left*scale
        cell_right = origin + native_right*scale
        map_left = origin
        map_right = origin + length*scale
        left = max(0, cell_left, map_left)
        right = min(viewport_size, cell_right, map_right)
        if right-left >= 15:
            center = origin + (native_left+cell/2)*scale
            # At a viewport edge, or when a native cell extends beyond the map,
            # centre the label in the part that can actually be seen.
            viewport_clipped = (max(cell_left, map_left) < 0
                                or min(cell_right, map_right) > viewport_size)
            if viewport_clipped or not left <= center <= right:
                center = (left+right)/2
            yield index, center
