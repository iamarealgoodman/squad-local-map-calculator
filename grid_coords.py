"""Squad's 300-metre grid and nested numeric-keypad coordinates."""
import math


def column_name(index):
    name = ''
    while index >= 0:
        index, remainder = divmod(index, 26)
        name = chr(ord('A') + remainder) + name
        index -= 1
    return name


def keypad_coordinate(x, y, cell=300, depth=2):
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


def visible_lines(origin, scale, length, step, lower, upper, skip_major=False):
    first = max(0, math.ceil((lower-origin)/(scale*step)))
    last = min(math.floor(length/step), math.floor((upper-origin)/(scale*step)))
    for index in range(first, last+1):
        if not skip_major or index % 3:
            yield origin + index*step*scale


def visible_cells(origin, scale, length, viewport_size, cell):
    first = max(0, math.floor(-origin/(scale*cell)))
    last = min(math.ceil(length/cell)-1, math.floor((viewport_size-origin)/(scale*cell)))
    for index in range(first, last+1):
        left = max(0, origin + index*cell*scale)
        right = min(viewport_size, origin + min(length,(index+1)*cell)*scale)
        if right-left >= 15:
            yield index, (left+right)/2
