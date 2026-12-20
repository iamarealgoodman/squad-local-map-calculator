"""Squad game ballistics and cached height-map data, evaluated locally."""
from dataclasses import dataclass
import json
import math
import re
import hashlib
import cv2
import numpy as np
from core import BASE, fetch, write_cache


def cached_bytes(store, relative, version='', decode=lambda raw: raw):
    if '..' in relative.split('/') or not re.fullmatch(r'[a-zA-Z0-9_./-]+', relative):
        raise ValueError('不支持的地图资源路径。')
    version = str(version)
    if version and not re.fullmatch(r'[a-zA-Z0-9_.-]+', version):
        version = hashlib.sha256(version.encode()).hexdigest()[:16]
    path = store.directory / (relative.replace('/', '_') + (('-' + version) if version else ''))
    if path.exists():
        try:
            return decode(path.read_bytes())
        except (ValueError, cv2.error):
            pass
    errors = []
    for resource_url in store.resource_urls(relative):
        try:
            raw = fetch(resource_url)
            result = decode(raw)
            write_cache(path, raw)
            return result
        except Exception as exc:
            errors.append(str(exc))
    raise OSError('地图资源下载失败：' + '；'.join(errors))


@dataclass
class HeightField:
    raw: np.ndarray
    extent: tuple  # map metres, left/right/top/bottom
    scale: float
    offset: float
    description: str

    def at(self, x, y):
        value = float(self.sample(x, y))
        if not math.isfinite(value):
            raise ValueError('选点超出高度图范围。')
        return value

    def sample(self, x, y):
        left, right, top, bottom = self.extent
        x, y = np.asarray(x), np.asarray(y)
        valid = ((left - .01 <= x) & (x <= right + .01)
                 & (top - .01 <= y) & (y <= bottom + .01))
        rows, cols = self.raw.shape
        fx = np.clip((np.where(valid, x, left) - left) / (right - left) * (cols - 1), 0, cols - 1)
        fy = np.clip((np.where(valid, y, top) - top) / (bottom - top) * (rows - 1), 0, rows - 1)
        c0, r0 = fx.astype(np.intp), fy.astype(np.intp)
        c1, r1 = np.minimum(c0 + 1, cols - 1), np.minimum(r0 + 1, rows - 1)
        a, b = fx - c0, fy - r0
        value = (self.raw[r0, c0] * (1-a) * (1-b)
                 + self.raw[r0, c1] * a * (1-b)
                 + self.raw[r1, c0] * (1-a) * b
                 + self.raw[r1, c1] * a * b)
        return np.where(valid, value * self.scale + self.offset, np.nan)


def load_height(store, meta):
    h16 = meta.get('height16')
    if h16 and h16.get('g2'):
        grid = h16['g2']
        raw = np.zeros((grid['rows'], grid['cols']), np.uint16)
        for tile in grid['tiles']:
            def decode(data):
                part = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
                if part is None or part.dtype != np.uint16 or part.shape != (tile['r'], tile['c']):
                    raise ValueError('高精度高度图格式不正确。')
                return part
            part = cached_bytes(store, meta['slug'] + '/' + tile['f'],
                                h16.get('v') or store.index.get('build', ''), decode)
            r, c = tile['ro'], tile['co']
            raw[r:r+tile['r'], c:c+tile['c']] = part
        b = grid.get('b', h16['bounds'])
        ox, oy = meta['bounds'][0] / 100, meta['bounds'][2] / 100
        extent = (b[0]-ox, b[1]-ox, b[2]-oy, b[3]-oy)
        return HeightField(raw, extent, grid.get('mpu', h16['mpu']),
                           grid.get('hmin', h16.get('hmin', 0)) + grid.get('zOff', h16.get('zOff', 0)),
                           '2米高精度高度（含建筑顶）')
    info = meta.get('height')
    if not info:
        raise ValueError('这张地图没有高度数据，无法计算仰角。')
    def decode(data):
        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError('无法读取地形高度图。')
        return image
    image = cached_bytes(store, meta['slug'] + '/' + info['png'], str(store.index.get('build', '')), decode)
    raw = 255 + image[:, :, 2].astype(np.int16) - image[:, :, 0].astype(np.int16)
    return HeightField(raw, (0, meta['w'], 0, meta['h']), info['scale'], info.get('zOff', 0), '标准地形高度')


def supported_weapons(weapons):
    if not isinstance(weapons, list):
        raise ValueError('武器数据格式不正确。')
    # The local solver handles the game's parabolic weapons. Do not silently
    # apply this model to UB-32's decelerating rockets.
    result = [w for w in weapons if not w.get('deceleration') and not w.get('mod')]
    if not result:
        raise ValueError('武器数据中没有当前计算器支持的武器。')
    for weapon in result:
        lo, hi = weapon['minElevation']
        if (not weapon['name'] or not weapon['shells']
                or weapon.get('gravityScale', 1) <= 0 or hi < lo
                or any(not shell['name'] or shell['velocity'] <= 0 for shell in weapon['shells'])):
            raise ValueError('武器参数格式不正确。')
    return result


def load_weapons(store):
    store.catalog()
    weapons = store.weapon_data
    if weapons is None:
        def decode(raw):
            data = json.loads(raw)
            supported_weapons(data)
            return data
        weapons = cached_bytes(store, 'weapons.json', decode=decode)
        store.weapon_data = weapons
    return supported_weapons(weapons)


def trajectory(weapon, shell, distance, dz):
    speed, gravity = shell['velocity'], 9.78 * weapon.get('gravityScale', 1)
    vertical = dz - weapon.get('heightOffset', 0)
    discriminant = speed**4 - gravity * (gravity * distance**2 + 2*vertical*speed**2)
    sign = 1 if weapon.get('angleType') == 'high' else -1
    launch = np.arctan((speed**2 + sign * np.sqrt(np.maximum(discriminant, 0)))
                       / (gravity * distance))
    elevation = np.degrees(launch) - weapon.get('angleOffset', 0)
    flight = distance / (speed * np.cos(launch))
    return discriminant, elevation, flight


def solve(weapon, shell, mortar, target, mortar_height, target_height):
    dx, dy = target[0]-mortar[0], target[1]-mortar[1]
    distance = math.hypot(dx, dy)
    bearing = math.degrees(math.atan2(dx, -dy)) % 360
    dz = target_height - mortar_height
    if distance < max(.01, shell.get('minDistance', 0)):
        raise ValueError(f'目标太近：最小距离 {shell.get("minDistance", 0)} 米')
    discriminant, elevation, tof = trajectory(weapon, shell, distance, dz)
    if discriminant < 0:
        raise ValueError('目标超出射程')
    lo, hi = weapon['minElevation']
    if not lo <= elevation <= hi:
        raise ValueError('仰角超出武器可调范围')
    if tof > weapon.get('projectileLifespan', float('inf')):
        raise ValueError('目标超出炮弹飞行时限')
    result = dict(distance=distance, bearing=bearing, dz=dz, elevation=elevation,
                  mil=elevation * 6400 / 360, tof=tof)
    if shell.get('moa', 0) > 0:
        spread_angle = math.radians(shell['moa'] / 60)
        aim = math.radians(elevation)
        speed = shell['velocity']
        gravity = 9.78 * weapon.get('gravityScale', 1)
        result['spread_h'] = math.sin(spread_angle) * speed * tof
        result['spread_v'] = abs(2 * speed**2 / gravity * math.cos(2*aim) * math.sin(spread_angle))
    return result


def range_limits(weapon, shell):
    """Same-height reference range, including angle limits and launch height."""
    lo, hi = weapon['minElevation']
    aim = np.linspace(lo, hi, 4001)
    angles = np.radians(aim + weapon.get('angleOffset', 0))
    speed, g = shell['velocity'], 9.78 * weapon.get('gravityScale', 1)
    vy = speed * np.sin(angles)
    flight = (vy + np.sqrt(vy*vy + 2*g*weapon.get('heightOffset', 0))) / g
    distances = speed * np.cos(angles) * flight
    valid = ((np.cos(angles) > 0) & (flight > 0)
             & (flight <= weapon.get('projectileLifespan', float('inf')))
             & (distances >= shell.get('minDistance', 0)))
    if not valid.any():
        return None
    # Sampling gives candidate extents; solve() enforces the selected high/low
    # branch, so weapons with a wide mechanical arc don't show unreachable arcs.
    candidates = distances[valid]
    legal = []
    for distance in (float(candidates.min()), float(candidates.max())):
        try:
            solve(weapon, shell, (0, 0), (distance, 0), 0, 0)
            legal.append(distance)
        except ValueError:
            legal.append(None)
    if legal[1] is None:
        # Rounding at the extreme trajectory can put a root just outside a limit.
        for distance in np.linspace(float(candidates.max())-.5, float(candidates.min()), 300):
            try:
                solve(weapon, shell, (0,0), (float(distance),0), 0,0)
                legal[1] = float(distance)
                break
            except ValueError:
                pass
    minimum = max(float(shell.get('minDistance', 0)), float(candidates.min()))
    return (minimum, legal[1]) if legal[1] is not None else None


def terrain_reach(weapon, shell, height, mortar, bounds=None):
    limits = range_limits(weapon, shell)
    if not limits:
        return None
    left, right, top, bottom = bounds if bounds is not None else height.extent
    x0, y0 = mortar
    mortar_height = height.at(*mortar)
    search_range = limits[1] * 1.25
    step = max(5, search_range / 160)
    distances = np.arange(1, int(search_range / step) + 1) * step
    if not distances.size:
        return None
    bearings = np.radians(np.arange(0, 360, 2))
    east, south = np.sin(bearings), -np.cos(bearings)
    with np.errstate(divide='ignore', invalid='ignore'):
        east_limit = np.where(east > 0, (right - x0) / east,
                              np.where(east < 0, (left - x0) / east, np.inf))
        south_limit = np.where(south > 0, (bottom - y0) / south,
                               np.where(south < 0, (top - y0) / south, np.inf))
    ray_limit = np.maximum(0.0, np.minimum(east_limit, south_limit))
    lo, hi = weapon['minElevation']
    minimum = max(.01, shell.get('minDistance', 0))
    lifespan = weapon.get('projectileLifespan', float('inf'))

    def reachable_at(px, py, distance):
        elevation_delta = height.sample(px, py) - mortar_height
        discriminant, elevation, flight = trajectory(weapon, shell, distance, elevation_delta)
        return (np.isfinite(elevation_delta) & (discriminant >= 0)
                & (distance >= minimum) & (lo <= elevation) & (elevation <= hi)
                & (flight <= lifespan))

    x = x0 + east[:, None] * distances
    y = y0 + south[:, None] * distances
    reachable = reachable_at(x, y, distances) & (distances <= ray_limit[:, None])
    furthest = np.max(np.where(reachable, distances, 0), axis=1)
    edge_distance = np.maximum(ray_limit, 1.0)
    edge_x = x0 + east * edge_distance
    edge_y = y0 + south * edge_distance
    at_edge = (ray_limit > .01) & reachable_at(edge_x, edge_y, edge_distance)
    furthest = np.where(at_edge, ray_limit, furthest)
    boundary = np.column_stack((x0 + east*furthest, y0 + south*furthest))
    return boundary, float(furthest.max())
