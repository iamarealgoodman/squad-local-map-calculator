"""Map-only following via the public Squad Wiki server and room endpoints."""
import json
import re
import threading
import time
import uuid
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from core import BASE


def request(path, body=None):
    headers = {'User-Agent': 'SC-Map/1.0', 'Accept': 'application/json',
               'Cache-Control': 'no-cache'}
    raw = None
    if body is not None:
        headers['Content-Type'] = 'application/json'
        raw = json.dumps(body).encode('utf8')
    with urlopen(Request(BASE + path, data=raw, headers=headers), timeout=40) as response:
        data = json.load(response)
    if data.get('ok') is not True:
        raise ValueError(str(data.get('message') or data.get('error') or '接口请求失败'))
    return data['data']


def search_servers(query):
    data = request('/api/deck/servers?' + urlencode(
        {'q': query.strip(), 'size': 100, 'sort': 'players'}))
    return data.get('items', [])


def resolve_map(catalog, layer='', slug=''):
    def norm(value):
        return re.sub(r'[^a-z0-9]', '', str(value).lower())
    if slug:
        for meta in catalog:
            if meta['slug'] == slug:
                return slug
    full = norm(layer)
    matches = []
    for meta in catalog:
        names = [meta['slug'], meta.get('key'), meta.get('name'), *meta.get('alias', [])]
        for name in names:
            key = norm(name) if name else ''
            if key and full.startswith(key):
                matches.append((len(key), meta['slug']))
    return max(matches)[1] if matches else None


class MapFollower:
    """One cancellable background subscription. Only map information is emitted."""

    def __init__(self, emit):
        self.emit = emit
        self.stop_event = threading.Event()
        self.generation = 0
        self.active = False
        self.thread = None

    def stop(self):
        self.stop_event.set()
        self.generation += 1
        self.active = False

    def start(self, kind, identifier, name=''):
        self.stop()
        self.active = True
        stop = self.stop_event = threading.Event()
        generation = self.generation

        def emit(event, value):
            if not stop.is_set():
                self.emit(event, generation, value)

        def run():
            try:
                if kind == 'server':
                    self.server_loop(identifier, stop, emit)
                else:
                    self.room_loop(identifier, name, stop, emit)
            except Exception as exc:
                emit('follow_end', str(exc))
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    @staticmethod
    def server_state(identifier):
        return request('/api/deck/servers/' + quote(identifier, safe=''))['server']

    def server_loop(self, identifier, stop, emit):
        previous = None
        while not stop.is_set():
            try:
                server = self.server_state(identifier)
                layer = server.get('map') or ''
                if layer and layer != previous:
                    emit('follow_map', (server.get('name', identifier), layer, ''))
                    previous = layer
                emit('follow_status', {
                    'name': server.get('name') or identifier,
                    'detail': f'{layer or "等待当前图层"} · {server.get("players", "?")}/{server.get("max", "?")} 人',
                    'server': {'name': server.get('name') or identifier, 'map': layer,
                               'players': server.get('players', '?'), 'max': server.get('max', '?')},
                })
            except Exception as exc:
                emit('follow_status', {'detail': f'服务器状态暂不可用，30 秒后重试：{exc}'})
            stop.wait(30)

    def room_loop(self, identifier, name, stop, emit):
        if not re.fullmatch(r'[a-hj-km-np-z2-9]{6}', identifier):
            raise ValueError('房间号应为 6 位字母和数字。')
        cid = uuid.uuid4().hex
        path = '/api/mroom/' + identifier
        joined = False
        state, server, sequence = {}, None, 0
        previous = None
        server_next = 0
        server_error = False
        try:
            data = request(path + '?' + urlencode({'cid': cid, 'name': name or 'SC 本地地图'}))
            joined = True
            emit('follow_joined', None)
            state, server, sequence = data.get('state') or {}, data.get('follow'), data.get('seq', 0)
            while not stop.is_set():
                try:
                    if server and server.get('pid'):
                        if time.monotonic() >= server_next:
                            try:
                                info = self.server_state(server['pid'])
                                current = (info.get('map') or '', '')
                                server_error = False
                            except (OSError, ValueError, KeyError):
                                current = previous
                                server_error = True
                            server_next = time.monotonic() + 30
                        else:
                            current = previous
                    else:
                        current = (state.get('layer') or '', state.get('map') or '')
                        server_error = False
                    if current and any(current) and current != previous:
                        emit('follow_map', ('房间 ' + identifier, *current))
                        previous = current
                    layer = next((value for value in (current or ()) if value), '等待地图')
                    detail = f'已连接 · {layer}'
                    if server:
                        detail += ' · 跟服：' + str(server.get('name', ''))
                    if server_error:
                        detail += ' · 服务器状态暂不可用'
                    emit('follow_status', {'name': '房间 ' + identifier, 'detail': detail})
                    started = time.monotonic()
                    data = request(path + '/poll?' + urlencode({'since': sequence, 'cid': cid}))
                    if stop.is_set():
                        break
                    if data.get('gap'):
                        data = request(path + '?' + urlencode({'cid': cid}))
                        state, server = data.get('state') or {}, data.get('follow')
                        server_next = 0
                    for event in data.get('evs', []):
                        if event.get('kind') == 'state':
                            state = event.get('data') or {}
                        elif event.get('kind') == 'follow':
                            server = event.get('data')
                            server_next = 0
                    sequence = max(sequence, data.get('seq', sequence))
                    if time.monotonic() - started < 1 and not data.get('evs'):
                        stop.wait(1.5)
                except HTTPError as exc:
                    if exc.code in (404, 409):
                        raise
                    emit('follow_status', {'detail': '房间连接中断，正在重试……'})
                    stop.wait(3)
                except (OSError, ValueError, KeyError):
                    emit('follow_status', {'detail': '房间连接中断，正在重试……'})
                    stop.wait(3)
        finally:
            if joined:
                try:
                    request(path + '/op', {'cid': cid, 'kind': 'leave'})
                except Exception:
                    pass
