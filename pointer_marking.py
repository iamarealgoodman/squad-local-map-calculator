"""Convert the live mouse pointer to a map position in a captured frame."""

ACTION_TARGET = 'target'
ACTION_MORTAR = 'mortar'
ACTION_MARK = 'mark'
MARK_ACTIONS = (ACTION_TARGET, ACTION_MORTAR)

# map_view_bounds adds this margin around dense terrain support so edge labels
# remain usable. Marking uses the verified interior instead.
MAP_EDGE_MARGIN = 6


def frame_point(cursor, monitor_bounds, frame_size):
    """Translate an absolute desktop cursor position into screenshot pixels."""
    if cursor is None or monitor_bounds is None or frame_size is None:
        return None
    left, top, right, bottom = monitor_bounds
    width, height = frame_size
    x, y = int(cursor[0]) - left, int(cursor[1]) - top
    if width != right - left or height != bottom - top:
        return None
    if not (0 <= x < width and 0 <= y < height):
        return None
    return x, y


def inside_map_panel(point, bounds):
    """Return whether a screenshot pixel lies inside verified map terrain."""
    if point is None or bounds is None:
        return False
    x, y = point
    x0, y0, x1, y1 = bounds
    x0, y0 = x0 + MAP_EDGE_MARGIN, y0 + MAP_EDGE_MARGIN
    x1, y1 = x1 - MAP_EDGE_MARGIN, y1 - MAP_EDGE_MARGIN
    return x0 <= x <= x1 and y0 <= y <= y1


def pointer_map_position(registration, bounds, point):
    """Map a screenshot cursor pixel to game metres, or return None outside it."""
    if registration is None or not inside_map_panel(point, bounds):
        return None
    return registration.point(*point)
