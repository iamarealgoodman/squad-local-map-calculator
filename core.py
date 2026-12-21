"""Screenshot registration and squad.wiki URL bridge. No game interaction."""
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, parse_qsl, urlencode, urlunsplit
from urllib.request import Request, urlopen
import hashlib
import json
import re
import threading
from tempfile import NamedTemporaryFile

import cv2
import numpy as np

from grid_coords import base_roll_x, calibration_source_sha256
from data_sources import DATA_SOURCES, source_url

DEFAULT_URL = ('https://www.squad.wiki/#/tools/mortar?map=tallil&w=Mortar'
               '&layer=Tallil_Invasion_v2_CL&m=2908.4%2C2557.8'
               '&t=3546.9%2C2241.6&tab=input')
BASE = 'https://www.squad.wiki'


def parse_url(url):
    parts = urlsplit(url.strip())
    if parts.scheme != 'https' or parts.netloc.lower() not in ('www.squad.wiki', 'squad.wiki'):
        raise ValueError('目前只支持 https://www.squad.wiki 的计算器链接。')
    route, _, query = parts.fragment.partition('?')
    if not route:
        route, query = parts.path, parts.query
    if route.rstrip('/') != '/tools/mortar':
        raise ValueError('请粘贴迫击炮计算器页面的完整链接。')
    params = dict(parse_qsl(query, keep_blank_values=True))
    slug = params.get('map', '')
    if not re.fullmatch(r'[a-zA-Z0-9_-]+', slug):
        raise ValueError('链接缺少 map 参数；请先在网页上选好地图，再复制地址。')
    return parts, params


def position_from_url(url, key):
    try:
        value = parse_url(url)[1].get(key, '').split(';')[0]
        x, y = value.split(',')[:2]
        p = (float(x), float(y))
        return p if np.isfinite(p).all() else None
    except (ValueError, IndexError):
        return None


def build_url(url, mortar, target):
    parts, params = parse_url(url)
    for key, point in [('m', mortar), ('t', target)]:
        if point is None or not np.isfinite(point).all():
            raise ValueError('请先选择炮位和目标。')
        params[key] = ','.join(f'{v:.1f}' for v in point)
    # An old selected-target index must not refer to a target removed by this tool.
    params.pop('i', None)
    fragment = '/tools/mortar?' + urlencode(params)
    return urlunsplit((parts.scheme, parts.netloc, '/', '', fragment))


def shift_url_positions_x(url, delta, width):
    """Shift saved horizontal map coordinates through a wrap-around boundary."""
    parts, params = parse_url(url)
    for key in ('m', 't'):
        if not params.get(key):
            continue
        shifted = []
        for item in params[key].split(';'):
            try:
                x, y = (float(value) for value in item.split(',')[:2])
                if not (np.isfinite(x) and np.isfinite(y)):
                    raise ValueError
                shifted.append(f'{(x + delta) % width:.6f},{y:.6f}')
            except ValueError:
                shifted.append(item)
        params[key] = ';'.join(shifted)
    return urlunsplit((parts.scheme, parts.netloc, '', '',
                       '/tools/mortar?' + urlencode(params)))


def fetch(url):
    req = Request(url, headers={'User-Agent': 'SC-Screenshot-Bridge/0.1', 'Cache-Control': 'no-cache'})
    with urlopen(req, timeout=25) as response:
        return response.read()


def source_label(url):
    host = (urlsplit(url).hostname or '').lower()
    if host.endswith('gitee.com'):
        return 'Gitee'
    if host.endswith('githubusercontent.com') or host.endswith('github.com'):
        return 'GitHub'
    if host.endswith('squad.wiki'):
        return '中文社区'
    return host or '数据源'


def write_cache(path, data):
    with NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(data)
        except Exception:
            file.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def correct_reference_image(image, slug, source_hash=None):
    """Undo a recorded horizontal wrap in a community reference bitmap."""
    expected = calibration_source_sha256(slug)
    if expected and source_hash and expected != str(source_hash).upper():
        return image
    shift = base_roll_x(slug)
    if not shift:
        return image
    return np.ascontiguousarray(np.roll(image, shift, axis=1))


def change_map_url(url, slug):
    parts, params = parse_url(url)
    if params['map'] == slug:
        return url
    if not re.fullmatch(r'[a-zA-Z0-9_-]+', slug):
        raise ValueError('地图名称格式不正确。')
    params['map'] = slug
    for key in ('layer', 'm', 't', 'room', 'i'):
        params.pop(key, None)
    params['tab'] = 'map'
    return urlunsplit((parts.scheme, parts.netloc, '/', '', '/tools/mortar?' + urlencode(params)))


class MapStore:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.index = None
        self.weapon_data = None
        self.update_report = None
        self.refs = {}
        self.lock = threading.RLock()
        self.catalog_source = None

    @staticmethod
    def validate_index(index):
        maps = index['maps']
        if not isinstance(maps, list) or not maps or not index.get('build'):
            raise ValueError('地图索引格式不正确。')
        for meta in maps:
            if (not re.fullmatch(r'[a-zA-Z0-9_-]+', meta['slug'])
                    or not re.fullmatch(r'[a-zA-Z0-9_.-]+', meta['img']['base'])
                    or not meta['name'] or not (meta['w'] > 0 and meta['h'] > 0)):
                raise ValueError('地图索引中存在无效地图。')
        if len({m['slug'] for m in maps}) != len(maps):
            raise ValueError('地图索引存在重复地图。')
        return index

    def read_snapshot(self):
        if self.index is None:
            path = self.directory / 'catalog-snapshot.json'
            if path.exists():
                try:
                    data = json.loads(path.read_bytes())
                    index = self.validate_index(data['index'])
                    if not isinstance(data['weapons'], list) or not data['weapons']:
                        raise ValueError('武器列表无效。')
                    self.index, self.weapon_data = index, data['weapons']
                    self._read_source()
                    report = data.get('update_report')
                    if isinstance(report, dict) and all(isinstance(report.get(key), list)
                                                        for key in ('maps', 'weapons', 'catalog')):
                        self.update_report = report
                except (OSError, ValueError, KeyError, TypeError):
                    pass

    def commit_snapshot(self):
        path = self.directory / 'catalog-snapshot.json'
        write_cache(path, json.dumps({'index': self.index, 'weapons': self.weapon_data,
                                      'update_report': self.update_report},
                                     ensure_ascii=False).encode('utf8'))

    def _set_source(self, source):
        self.catalog_source = source
        write_cache(self.directory / 'catalog-source.json',
                    json.dumps(source, ensure_ascii=False).encode('utf8'))

    def _read_source(self):
        if self.catalog_source is not None:
            return self.catalog_source
        try:
            source = json.loads((self.directory / 'catalog-source.json').read_bytes())
            if isinstance(source, dict) and source.get('root') and source.get('kind'):
                self.catalog_source = source
        except (OSError, ValueError, TypeError):
            pass
        if self.catalog_source is None:
            self.catalog_source = DATA_SOURCES[0]
        return self.catalog_source

    def _load_remote_catalog(self):
        errors = []
        for source in DATA_SOURCES:
            try:
                index = self.validate_index(json.loads(fetch(source_url(source, 'index.json'))))
                weapons = json.loads(fetch(source_url(source, 'weapons.json')))
                if not isinstance(weapons, list) or not weapons:
                    raise ValueError('武器目录格式不正确。')
                self._set_source(source)
                return index, weapons
            except Exception as exc:
                errors.append(f"{source['label']}：{exc}")
        raise OSError('；'.join(errors))

    def download_catalog(self):
        with self.lock:
            index, weapons = self._load_remote_catalog()
            self.index, self.weapon_data = index, weapons
            return index, weapons

    def resource_urls(self, relative):
        # Keep every map resource on the same priority order as the catalog.
        # Otherwise a cache that remembered GitHub as its last working catalog
        # would silently keep downloading large images from GitHub after Gitee
        # became the preferred source.
        return [source_url(source, relative) for source in DATA_SOURCES]

    def catalog(self):
        with self.lock:
            return self._catalog()

    def _catalog(self):
        self.read_snapshot()
        if self.index is None:
            index_file = self.directory / 'index.json'
            try:
                if index_file.exists():
                    data = index_file.read_bytes()
                    index = json.loads(data)
                    self.validate_index(index)
                    self._read_source()
                else:
                    index, weapons = self._load_remote_catalog()
                    data = json.dumps(index, ensure_ascii=False).encode('utf8')
                    write_cache(index_file, data)
                    write_cache(self.directory / 'weapons.json',
                                json.dumps(weapons, ensure_ascii=False).encode('utf8'))
                    self.weapon_data = weapons
            except Exception:
                if not index_file.exists():
                    raise
                index = json.loads(index_file.read_bytes())
            self.index = index
        return self.index['maps']

    def reference(self, url, activity=None):
        with self.lock:
            return self._reference(url, activity)

    def _reference(self, url, activity=None):
        _, params = parse_url(url)
        self._catalog()
        slug = params['map']
        if slug in self.refs:
            return self.refs[slug]
        meta = next((m for m in self.index['maps'] if m['slug'] == slug), None)
        if meta is None:
            raise ValueError(f'地图索引中找不到 {slug}，请检查网址里的地图名称。')
        filename = meta['img']['base']
        if not re.fullmatch(r'[a-zA-Z0-9_.-]+', filename):
            raise ValueError('地图资源路径不受支持。')
        version = hashlib.sha256((str(self.index.get('build', ''))
                                  + str((self._read_source() or {}).get('root', ''))).encode()).hexdigest()[:10]
        path = self.directory / f'{slug}-{version}-{filename}'
        image = None
        if path.exists():
            image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raw = None
            for resource_url in self.resource_urls(f'{slug}/{filename}'):
                try:
                    if activity:
                        activity(source_label(resource_url))
                    raw = fetch(resource_url)
                    image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
                    if image is not None:
                        break
                except Exception:
                    pass
            if image is None:
                raise ValueError('下载的底图无法读取，请稍后重试。')
            write_cache(path, raw)
        source = self._read_source() or {}
        if source.get('kind') == 'community':
            image = correct_reference_image(image, slug, meta.get('baseSourceSha256'))
        self.refs[slug] = (meta, image)
        return meta, image


def _features(image, max_side=2400):
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    scale = min(1., max_side / max(gray.shape))
    if scale < 1:
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    detector = cv2.SIFT_create(nfeatures=16000, contrastThreshold=0.025)
    kp, desc = detector.detectAndCompute(gray, None)
    points = np.float32([p.pt for p in kp]).reshape(-1, 2) / scale
    return points, desc


@dataclass
class Registration:
    matrix: np.ndarray  # screenshot pixels -> reference image pixels
    reference_size: tuple
    map_size: tuple
    inliers: int
    matches: int
    error_pixels: float
    support: np.ndarray

    def point(self, x, y):
        # Refuse clicks far outside the features used to establish the transform.
        hull = cv2.convexHull(self.support.astype(np.float32))
        if cv2.pointPolygonTest(hull, (float(x), float(y)), True) < -80:
            raise ValueError('这个位置离已匹配区域太远。请放大或框选包含该位置的地图后重试。')
        px, py = self.matrix @ np.array([x, y, 1.])
        rw, rh = self.reference_size
        mw, mh = self.map_size
        result = (float(px / rw * mw), float(py / rh * mh))
        if not (0 <= result[0] <= mw and 0 <= result[1] <= mh):
            raise ValueError('点击位置不在底图范围内。请点地图中的位置。')
        return result


def register(screenshot, reference, map_size):
    src, ds = _features(screenshot)
    dst, dr = _features(reference)
    if ds is None or dr is None or min(len(ds), len(dr)) < 12:
        raise ValueError('地图特征不足。请打开游戏地图，显示更多道路、建筑后再截图。')
    pairs = cv2.BFMatcher(cv2.NORM_L2).knnMatch(ds, dr, k=2)
    good = [a for pair in pairs if len(pair) == 2 for a, b in [pair]
            if a.distance < .70 * b.distance]
    if len(good) < 14:
        raise ValueError('没有找到足够的相同地形。请确认所选地图与游戏一致，或缩小游戏地图。')
    a = np.float32([src[m.queryIdx] for m in good])
    b = np.float32([dst[m.trainIdx] for m in good])
    matrix, mask = cv2.estimateAffinePartial2D(
        a, b, method=cv2.RANSAC, ransacReprojThreshold=4.,
        maxIters=5000, confidence=.999, refineIters=15)
    if matrix is None or mask is None:
        raise ValueError('地图匹配失败，请框选地图后重试。')
    mask = mask.ravel().astype(bool)
    count = int(mask.sum())
    if count < 12 or count / len(good) < .35:
        raise ValueError('匹配结果不可靠，已停止生成坐标。请换一张更清晰的地图截图。')
    support = a[mask]
    area = cv2.contourArea(cv2.convexHull(support))
    if area < 2500:
        raise ValueError('匹配特征过于集中。请显示更大一片地形后重试。')
    # North-up game maps have uniform scale and little or no rotation.
    angle = np.degrees(np.arctan2(matrix[1, 0], matrix[0, 0]))
    if abs(angle) > 8:
        raise ValueError('检测到异常地图旋转，已拒绝本次匹配。')
    predicted = a[mask] @ matrix[:, :2].T + matrix[:, 2]
    error = float(np.median(np.linalg.norm(predicted - b[mask], axis=1)))
    return Registration(matrix, (reference.shape[1], reference.shape[0]),
                        map_size, count, len(good), error, support)


def map_view_bounds(screenshot, reference, registration):
    """Find the visible map panel using locally correlated, aligned terrain.

    A SIFT bounding box alone may omit untextured map edges. Dense local
    correlation extends the crop through terrain while rejecting menus and HUD.
    Returned bounds are always in ORIGINAL screenshot coordinates.
    """
    height, width = screenshot.shape[:2]
    scale = min(1., 1400 / max(height, width))
    shot = cv2.cvtColor(screenshot, cv2.COLOR_BGR2GRAY).astype(np.float32)
    if scale < 1:
        shot = cv2.resize(shot, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    sh, sw = shot.shape
    # Use the actual resize ratios to avoid cumulative rounding at the edges.
    sx, sy = sw / width, sh / height
    matrix = registration.matrix.copy()
    matrix[:, 0] /= sx
    matrix[:, 1] /= sy
    ref = cv2.cvtColor(reference, cv2.COLOR_BGR2GRAY).astype(np.float32)
    aligned = cv2.warpAffine(ref, matrix, (sw, sh),
                             flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
    shot = cv2.GaussianBlur(shot, (3, 3), 0)
    aligned = cv2.GaussianBlur(aligned, (3, 3), 0)
    # Compare detail rather than broad brown/green shading: the deployment UI
    # contains blurred map-like backgrounds that otherwise correlate by chance.
    shot -= cv2.GaussianBlur(shot, (0, 0), 3)
    aligned -= cv2.GaussianBlur(aligned, (0, 0), 3)
    mean = lambda a: cv2.boxFilter(a, -1, (25, 25), normalize=True)
    ma, mb = mean(shot), mean(aligned)
    va = np.maximum(0, mean(shot * shot) - ma * ma)
    vb = np.maximum(0, mean(aligned * aligned) - mb * mb)
    covariance = mean(shot * aligned) - ma * mb
    correlation = covariance / np.sqrt(np.maximum(va * vb, 1e-6))
    matching = (correlation > .60) & (va > 4) & (vb > 4) & (va > .18 * vb)

    support = registration.support * np.array([sx, sy])
    x0, y0 = np.floor(support.min(axis=0)).astype(int)
    x1, y1 = np.ceil(support.max(axis=0)).astype(int) + 1
    x0, x1 = max(0, x0), min(sw, x1)
    y0, y1 = max(0, y0), min(sh, y1)
    verified = (x0, y0, x1, y1)
    # Project only across verified terrain, so matching text elsewhere cannot
    # pull the crop into another part of the screen.
    rows = matching[:, x0:x1].mean(axis=1).astype(np.float32)
    cols = matching[y0:y1, :].mean(axis=0).astype(np.float32)
    smooth = lambda a: np.convolve(a, np.ones(9) / 9, mode='same')
    ys = np.flatnonzero(smooth(rows) > .06)
    xs = np.flatnonzero(smooth(cols) > .06)
    if len(xs) and len(ys):
        x0, x1 = min(x0, xs[0]), max(x1, xs[-1] + 1)
        y0, y1 = min(y0, ys[0]), max(y1, ys[-1] + 1)
    vx0, vy0, vx1, vy1 = verified
    px, py = max(15, (vx1-vx0)*.25), max(15, (vy1-vy0)*.25)
    x0, x1 = max(x0, vx0-px), min(x1, vx1+px)
    y0, y1 = max(y0, vy0-py), min(y1, vy1+py)
    # A small border keeps edge labels and markers usable; don't guess a large
    # rectangle when dense comparison has too little texture.
    margin = 6
    return (max(0, int(x0 / sx) - margin), max(0, int(y0 / sy) - margin),
            min(width, int(np.ceil(x1 / sx)) + margin),
            min(height, int(np.ceil(y1 / sy)) + margin))


def reference_bounds(registration, screenshot_bounds):
    x0, y0, x1, y1 = screenshot_bounds
    corners = np.array([[x0, y0, 1], [x1, y0, 1], [x1, y1, 1], [x0, y1, 1]])
    mapped = corners @ registration.matrix.T
    w, h = registration.reference_size
    lower = np.maximum([0, 0], mapped.min(axis=0))
    upper = np.minimum([w, h], mapped.max(axis=0))
    if np.any(upper - lower < 1):
        raise ValueError('识别区域不在原图范围内。')
    return tuple(float(v) for v in (*lower, *upper))
