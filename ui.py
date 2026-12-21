"""Self-contained map viewer and calculator with local screenshot alignment."""
import ctypes
from ctypes import wintypes
from datetime import datetime
import json
import math
import os
from pathlib import Path
import queue
import re
import threading
import time
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk
import sys
from urllib.parse import urlencode, urlsplit, urlunsplit
import webbrowser

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageGrab, ImageTk

from core import (BASE, DEFAULT_URL, MapStore, fetch, parse_url, position_from_url, change_map_url,
                  register, map_view_bounds, reference_bounds, build_url, write_cache,
                  shift_url_positions_x)
from ballistics import load_height, load_weapons, supported_weapons, solve, terrain_reach
from data_updates import compare_catalogs
from following import MapFollower, resolve_map, search_servers
from hotkeys import (DEFAULT_HOTKEY, HotkeyListener, bindings_for, hotkey_from_event,
                     normalize_hotkey)
from mapview import MapViewport
from grid_coords import (column_name, grid_levels, grid_offset, keypad_coordinate,
                         keypad_digit, legacy_coordinate_shift, legacy_coordinate_width,
                         scale_bar_levels, visible_cells, visible_lines)
from targets import TargetPlan
from target_labels import target_labels
from target_results import TargetResultsPanel
from overlay import TargetOverlay
from markers import draw_mortar, draw_target
from handcursors import create_grab_cursor
from mapcaption import detect_caption
from raster import RasterPyramid
from theme import BG, PANEL, BORDER, TEXT, MUTED, ACCENT, ACTIVE, FOLLOW, MAP_BG, configure_theme, configure_titlebar
from app_updates import check_for_update, download_update_package, launch_update_installer
from pointer_marking import (ACTION_MARK, ACTION_MORTAR, ACTION_TARGET, MARK_ACTIONS,
                             frame_point, pointer_map_position)
from __version__ import __version__

def app_home():
    if getattr(sys, 'frozen', False):
        base = os.environ.get('LOCALAPPDATA')
        root = Path(base) if base else Path.home() / 'AppData' / 'Local'
        path = root / 'SquadMapCalculator'
        path.mkdir(parents=True, exist_ok=True)
        return path
    return Path(__file__).resolve().parent


HOME = app_home()
DEFAULT_APPEARANCE = {'mortar': '#69dfb3', 'target': '#ff555f',
                      'range': '#ffad38', 'minimum_range': '#d89d68'}
W_NAMES = {'Mortar': '81/82毫米迫击炮', 'Tech.Mortar': '皮卡迫击炮',
           'HellCannon': '地狱炮', 'M1064M121': 'M121自行迫击炮',
           'BM-21Grad': 'BM-21冰雹', 'Mk19': 'Mk19', 'BTR4-AGS': 'BTR-4 AGS',
           'UB-32': 'UB-32火箭巢', 'Tech.UB-32': '皮卡UB-32火箭巢'}


def foreground_monitor_bounds():
    """Return the monitor containing the foreground window in desktop pixels."""
    if sys.platform != 'win32':
        return None
    class MonitorInfo(ctypes.Structure):
        _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', wintypes.RECT),
                    ('rcWork', wintypes.RECT), ('dwFlags', wintypes.DWORD)]
    u = ctypes.windll.user32
    u.GetForegroundWindow.restype = wintypes.HWND
    u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    u.MonitorFromWindow.restype = wintypes.HANDLE
    u.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MonitorInfo)]
    info = MonitorInfo()
    info.cbSize = ctypes.sizeof(info)
    if not u.GetMonitorInfoW(u.MonitorFromWindow(u.GetForegroundWindow(), 2), ctypes.byref(info)):
        return None
    r = info.rcMonitor
    return r.left, r.top, r.right, r.bottom


def capture_monitor(bounds=None):
    if sys.platform != 'win32':
        return ImageGrab.grab()
    bounds = bounds or foreground_monitor_bounds()
    if bounds is None:
        raise OSError('无法获取显示器范围。')
    return ImageGrab.grab(bbox=bounds, all_screens=True)


def pointer_screen_position():
    """Read the Windows cursor position when the hotkey message arrives."""
    if sys.platform != 'win32':
        return None
    point = wintypes.POINT()
    if ctypes.windll.user32.GetCursorPos(ctypes.byref(point)):
        return int(point.x), int(point.y)
    return None


class App:
    def __init__(self, root):
        self.root = root
        root.title('Squad 本地地图计算器')
        root.geometry('1320x940')
        root.minsize(1050, 740)
        self.store = MapStore(HOME / '.cache')
        self.events = queue.Queue()
        self.follower = MapFollower(lambda kind, token, data: self.events.put((kind, token, data)))
        self.search_generation = 0
        self.follow_target = None
        self.follow_kind = None
        self.follow_id = None
        self.pending_follow = self.load_follow_config()
        self.room_connected = False
        self.room_join_window = None
        self.server_results = []
        self.favorite_servers = self.load_favorites()
        self.favorite_errors = {}
        self.favorite_generation = 0
        self.data_updating = False
        self.update_report_window = None
        self.app_update_window = None
        self.app_update_checking = False
        self.app_update_downloading = False
        self.app_update_installing = False
        self.app_update_error = False
        self.app_update_generation = 0
        self.app_update_percent = 0
        self.app_update_message_text = ''
        self.available_update = None
        self.bundle_lock = threading.RLock()
        self.bundles = {}
        self.resources = (self.store, self.bundles, self.bundle_lock)
        self.image = self.reference = self.meta = self.height = None
        self.registration = self.map_bounds = self.last_region = None
        self.generation = self.map_generation = 0
        self.busy = self.capture_pending = self.closed = False
        self.capture_after = self.drag = None
        self._pan_render_after = None
        self._zoom_frame_after = self._zoom_settle_after = None
        self._zoom_interacting = False
        self._pointer_position = None
        self._pointer_items = None
        self._digit_images = {}
        self.markers = {}
        self.viewport = MapViewport()
        self.url = self.load_url()
        self.points = {key: position_from_url(self.url, key) for key in ('m', 't')}
        self.other_plans = {}
        self.plan = self.load_plan()
        self.appearance = self.load_appearance()
        self.appearance_window = None
        self.hotkey_config = self.load_hotkey_config()
        self.pending_mark = None
        self.overlay = None
        self.overlay_state = self.load_overlay_state()
        self.sync_points()
        self.solutions = {}
        self.terrain_range = None
        self.minimum_range = 0
        self._range_inputs = None
        self.maps = self.weapons = []
        self.map_options = self.weapon_options = {}
        self.mode = tk.StringVar(value='t' if self.plan.mortar else 'm')
        self.map_choice = tk.StringVar()
        self.weapon_choice = tk.StringVar()
        self.shell_choice = tk.StringVar()
        self.show_region = tk.BooleanVar(value=True)
        self.show_grid = tk.BooleanVar(value=True)
        self.show_range = tk.BooleanVar(value=True)
        self.show_spread = tk.BooleanVar(value=True)
        self.auto_map = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value='正在加载地图及武器列表……')
        self.coords = tk.StringVar()
        self.capture_status = tk.StringVar(value='截图在本机识别地图和视角')
        self.follow_heading = tk.StringVar(value='未开启跟随')
        self.follow_name = tk.StringVar()
        self.follow_status = tk.StringVar(value='搜索服务器或输入房间号即可开始跟随。')
        self.follow_summary = tk.StringVar()
        self.server_query = tk.StringVar(value=(self.pending_follow or {}).get('query', ''))
        self.server_search_status = tk.StringVar(value='输入服务器名称的关键词搜索。')
        self.favorite_status = tk.StringVar(value='收藏服务器后，下次打开会自动刷新状态。')
        self.room_code = tk.StringVar()
        self.room_notice = tk.StringVar(value='房间只同步地图，点位在本地保存。')
        self.data_status = tk.StringVar(value='数据加载中')
        self.hotkey_status = tk.StringVar(value='正在注册全局快捷键……')
        self.hotkey_hint = tk.StringVar(value=self.hotkey_hint_text())
        self.result = tk.StringVar(value='选好炮位和目标，即可在本地计算')
        self.setup_ui()
        if self.overlay_state.get('enabled'):
            root.after(120, self.show_overlay)
        self.update_coords()
        self.start_hotkeys()
        root.protocol('WM_DELETE_WINDOW', self.close)
        self.poll()
        self.load_catalog()
        self.root.after(800, self.check_app_update)

    def load_url(self):
        self.map_selected = False
        try:
            data = json.loads((HOME / 'settings.json').read_text('utf-8'))
            url = data['url']
            params = parse_url(url)[1]
            if int(data.get('version', 0)) < 3 and params.get('map') == 'mutaha':
                delta = legacy_coordinate_shift('mutaha')
                width = legacy_coordinate_width('mutaha')
                if delta and width:
                    url = shift_url_positions_x(url, delta, width)
            self.map_selected = True
            return url
        except (OSError, ValueError, KeyError):
            # Start with a preview only, without the sample link's positions.
            return DEFAULT_URL.split('&m=', 1)[0]

    def load_plan(self):
        try:
            data = json.loads((HOME / 'settings.json').read_text('utf-8'))
            legacy = int(data.get('version', 0)) < 3
            if isinstance(data.get('other_plans'), dict):
                self.other_plans = {}
                for slug, value in data['other_plans'].items():
                    other = TargetPlan.restore(value)
                    if legacy and slug == 'mutaha':
                        delta = legacy_coordinate_shift(slug)
                        width = legacy_coordinate_width(slug)
                        if delta and width:
                            other.shift_x(delta, width)
                    self.other_plans[slug] = other.export()
            if data.get('plan_map') == parse_url(self.url)[1]['map'] and isinstance(data.get('plan'), dict):
                plan = TargetPlan.restore(data['plan'])
                if legacy and data.get('plan_map') == 'mutaha':
                    delta = legacy_coordinate_shift('mutaha')
                    width = legacy_coordinate_width('mutaha')
                    if delta and width:
                        plan.shift_x(delta, width)
                return plan
        except (OSError, ValueError, KeyError, TypeError):
            pass
        plan = TargetPlan(mortar=self.points['m'])
        if self.points['t']:
            plan.add(self.points['t'])
        return plan

    @staticmethod
    def load_follow_config():
        try:
            config = json.loads((HOME / 'follow.json').read_text('utf-8'))
            if not isinstance(config, dict):
                return None
            kind, identifier = config.get('kind'), config.get('id')
            if kind not in ('server', 'room') or not isinstance(identifier, str) or not identifier.strip():
                return None
            if kind == 'room' and not re.fullmatch(r'[a-hj-km-np-z2-9]{6}', identifier):
                return None
            name = config.get('name')
            query = config.get('query')
            return {'kind': kind, 'id': identifier, 'name': name if isinstance(name, str) else identifier,
                    'query': query if isinstance(query, str) else ''}
        except (OSError, ValueError):
            return None

    def save_follow_config(self, config):
        try:
            write_cache(HOME / 'follow.json', json.dumps(config, ensure_ascii=False).encode('utf-8'))
        except OSError as exc:
            self.status.set('跟随配置保存失败：' + str(exc))

    @staticmethod
    def load_favorites():
        favorites, seen = [], set()
        try:
            data = json.loads((HOME / 'favorites.json').read_text('utf-8'))
        except (OSError, ValueError):
            return favorites
        items = data.get('servers') if isinstance(data, dict) else None
        if not isinstance(items, list):
            return favorites
        for item in items:
            if not isinstance(item, dict):
                continue
            identifier = item.get('id')
            if not isinstance(identifier, str) or not identifier.strip():
                continue
            identifier = identifier.strip()
            if identifier in seen:
                continue
            seen.add(identifier)
            name = item.get('name')
            layer = item.get('map')
            favorites.append({
                'id': identifier,
                'name': name if isinstance(name, str) and name else identifier,
                'map': layer if isinstance(layer, str) else '',
                'players': item.get('players', '?'),
                'max': item.get('max', '?'),
            })
        return favorites

    def save_favorites(self):
        try:
            write_cache(HOME / 'favorites.json',
                        json.dumps({'servers': self.favorite_servers}, ensure_ascii=False).encode('utf-8'))
        except OSError as exc:
            self.status.set('收藏保存失败：' + str(exc))

    def favorite_ids(self):
        return {str(item['id']) for item in getattr(self, 'favorite_servers', [])}

    def toggle_favorite(self, server):
        identifier = str(server.get('id', '')).strip()
        if not identifier:
            return False
        favorites = getattr(self, 'favorite_servers', None)
        if favorites is None:
            favorites = self.favorite_servers = []
        for index, item in enumerate(favorites):
            if str(item['id']) == identifier:
                favorites.pop(index)
                self.save_favorites()
                return False
        favorites.append({
            'id': identifier,
            'name': server.get('name') or identifier,
            'map': server.get('map') or '',
            'players': server.get('players', '?'),
            'max': server.get('max', '?'),
        })
        self.save_favorites()
        return True

    def restore_follow(self):
        config = self.pending_follow
        if not config:
            return
        kind, identifier, name = config['kind'], config['id'], config['name']
        if kind == 'server':
            if not any(str(item['id']) == identifier for item in self.server_results):
                self.server_results.append({'id': identifier, 'name': name, 'map': ''})
        else:
            self.room_code.set(identifier)
        self.start_follow(kind, identifier, name)

    def sync_points(self):
        active = self.plan.active()
        self.points = {'m': self.plan.mortar, 't': active['position'] if active else None}

    @staticmethod
    def load_appearance():
        colors = DEFAULT_APPEARANCE.copy()
        try:
            saved = json.loads((HOME / 'appearance.json').read_text('utf-8'))
            if isinstance(saved, dict):
                for key in colors:
                    value = saved.get(key)
                    if isinstance(value, str) and re.fullmatch(r'#[0-9a-fA-F]{6}', value):
                        colors[key] = value
        except (OSError, ValueError):
            pass
        return colors

    @staticmethod
    def load_hotkey_config():
        try:
            saved = json.loads((HOME / 'hotkey.json').read_text('utf-8'))
        except (OSError, ValueError):
            return dict(DEFAULT_HOTKEY)
        if isinstance(saved, dict):
            if saved.get('version') == 3:
                saved = saved.get('marker')
            elif saved.get('version') == 2:
                # 1.3.5 recorded separate target and mortar keys. Keep the
                # target key and let its first/second press sequence drive mode.
                saved = saved.get('target')
        return normalize_hotkey(saved) or dict(DEFAULT_HOTKEY)

    def hotkey_hint_text(self):
        return f'{self.hotkey_config["label"]} 自动标点（先炮位后目标）  ·  右键设置或转换'

    def save_hotkey_config(self):
        try:
            write_cache(HOME / 'hotkey.json',
                        json.dumps({'version': 3, 'marker': self.hotkey_config},
                                   ensure_ascii=False).encode('utf-8'))
        except OSError as exc:
            self.status.set('快捷键保存失败：' + str(exc))

    def start_hotkeys(self):
        def capture_at_pointer(action):
            cursor = pointer_screen_position() if action == ACTION_MARK else None
            self.events.put(('capture', 0, {'action': action, 'cursor': cursor}))
        self.hotkeys = HotkeyListener(lambda: self.events.put(('capture', 0, None)),
                                     lambda s: self.events.put(('hotkey_status', 0, s)),
                                     bindings=bindings_for(self.hotkey_config),
                                     on_action=capture_at_pointer)
        self.hotkeys.start()

    def apply_hotkey_config(self, config):
        marker = normalize_hotkey(config)
        if marker is None:
            return False
        if marker == self.hotkey_config:
            return True
        old = getattr(self, 'hotkeys', None)
        if old is not None:
            old.stop()
            thread = getattr(old, 'thread', None)
            if thread is not None and thread.is_alive():
                thread.join(timeout=2)
        self.hotkey_config = marker
        self.save_hotkey_config()
        if getattr(self, 'hotkey_hint', None) is not None:
            self.hotkey_hint.set(self.hotkey_hint_text())
        self.hotkey_status.set('正在重新注册全局快捷键……')
        self.start_hotkeys()
        self.status.set('快捷标点快捷键已更新。')
        return True

    @staticmethod
    def load_overlay_state():
        state = {'enabled': False, 'x': None, 'y': None, 'locked': False}
        try:
            saved = json.loads((HOME / 'overlay.json').read_text('utf-8'))
        except (OSError, ValueError):
            return state
        if isinstance(saved, dict):
            state['enabled'] = saved.get('enabled') is True
            for key in ('x', 'y'):
                value = saved.get(key)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    state[key] = int(value)
            state['locked'] = state['enabled'] and saved.get('locked') is True
        return state

    def save_overlay_state(self):
        try:
            write_cache(HOME / 'overlay.json',
                        json.dumps(self.overlay_state, ensure_ascii=False).encode('utf-8'))
        except OSError as exc:
            self.status.set('置顶显示设置保存失败：' + str(exc))

    def show_overlay(self):
        if getattr(self, 'overlay', None) is not None:
            self.overlay.resume()
            self.update_target_results(self.weapon_options.get(self.weapon_choice.get()))
            return
        state = self.overlay_state
        position = (state.get('x'), state.get('y')) if state.get('x') is not None and state.get('y') is not None else None
        locked = bool(state.get('locked'))
        self.overlay = TargetOverlay(self.root, self.close_overlay, self.overlay_moved, position,
                                     on_lock=self.overlay_lock_changed, locked=locked)
        weapon = self.weapon_options.get(self.weapon_choice.get())
        self.overlay.update_results(self.plan, self.solutions, weapon.get('unit') if weapon else None,
                                    self.target_label_map())
        state['enabled'] = True
        if getattr(self, 'target_results', None) is not None:
            self.target_results.set_overlay_state(True)
            self.target_results.set_overlay_locked(locked)
        self.save_overlay_state()

    def close_overlay(self):
        overlay = getattr(self, 'overlay', None)
        self.overlay = None
        if overlay is not None:
            overlay.destroy()
        self.overlay_state['enabled'] = False
        self.overlay_state['locked'] = False
        if getattr(self, 'target_results', None) is not None:
            self.target_results.set_overlay_state(False)
        self.save_overlay_state()

    def toggle_overlay(self):
        if getattr(self, 'overlay', None) is not None:
            if self.overlay_state.get('locked'):
                self.set_overlay_locked(False)
            else:
                self.close_overlay()
        else:
            self.show_overlay()

    def overlay_lock_changed(self, locked):
        """Synchronize a lock clicked on the overlay with the main window."""
        locked = bool(locked)
        self.overlay_state['locked'] = locked
        if getattr(self, 'target_results', None) is not None:
            self.target_results.set_overlay_locked(locked)
        self.save_overlay_state()
        self.status.set('悬浮窗已锁定为鼠标穿透，请回到主程序解锁。' if locked
                        else '悬浮窗已解锁，可拖动或关闭。')

    def set_overlay_locked(self, locked):
        locked = bool(locked)
        overlay = getattr(self, 'overlay', None)
        if overlay is not None:
            overlay.set_locked(locked)
        self.overlay_lock_changed(locked)

    def overlay_moved(self, x, y):
        self.overlay_state.update(x=int(x), y=int(y))
        self.save_overlay_state()

    def appearance_dialog(self):
        if self.appearance_window is not None and self.appearance_window.winfo_exists():
            self.appearance_window.lift()
            return
        original = self.appearance.copy()
        original_hotkey = self.hotkey_config.copy()
        pending_hotkey = [self.hotkey_config.copy()]
        recording = [False]
        window = self.appearance_window = tk.Toplevel(self.root)
        window.title('设置')
        window.configure(background=BG)
        window.transient(self.root)
        window.resizable(False, False)
        panel = ttk.Frame(window, padding=16)
        panel.pack(fill='both', expand=True)
        ttk.Label(panel, text='地图颜色', font=('Microsoft YaHei UI', 13, 'bold')).pack(anchor='w')
        table = ttk.Frame(panel)
        table.pack(fill='x', pady=(10, 12))
        swatches = {}
        labels = (('mortar', '炮位（图标、外框、文字）'),
                  ('target', '目标（准星、外圈、文字、散布）'),
                  ('range', '最大射程边界'), ('minimum_range', '最小距离圈'))

        def preview():
            for key, (swatch, value) in swatches.items():
                swatch.configure(background=self.appearance[key])
                value.configure(text=self.appearance[key].upper())
            self.draw()

        def choose(key, title):
            _, color = colorchooser.askcolor(self.appearance[key], title=title, parent=window)
            if color:
                self.appearance[key] = color
                preview()

        def reset():
            self.appearance = DEFAULT_APPEARANCE.copy()
            preview()

        def finish(save):
            if save:
                try:
                    write_cache(HOME / 'appearance.json', json.dumps(self.appearance).encode('utf-8'))
                except OSError as exc:
                    messagebox.showerror('保存失败', str(exc), parent=window)
                    return
                if pending_hotkey[0] != original_hotkey:
                    self.apply_hotkey_config(pending_hotkey[0])
            else:
                self.appearance = original
                self.draw()
            window.destroy()
            self.appearance_window = None

        for row, (key, title) in enumerate(labels):
            ttk.Label(table, text=title).grid(row=row, column=0, sticky='w', pady=6)
            swatch = tk.Label(table, width=3, background=self.appearance[key], relief='flat', borderwidth=0,
                              highlightthickness=1, highlightbackground=BORDER)
            swatch.grid(row=row, column=1, padx=(16, 6), pady=7, sticky='ns')
            value = ttk.Label(table, width=8, text=self.appearance[key].upper())
            value.grid(row=row, column=2, sticky='w')
            ttk.Button(table, text='选择颜色', command=lambda k=key, t=title: choose(k,t)).grid(
                row=row, column=3, padx=(10, 0), pady=3)
            swatches[key] = (swatch, value)
        tk.Frame(panel, background=BORDER, height=1).pack(fill='x', pady=(4, 12))
        ttk.Label(panel, text='快捷标点', font=('Microsoft YaHei UI', 11, 'bold')).pack(anchor='w')
        help_text = ('在游戏中把鼠标移到地图位置后按键，程序会定位并尝试落点：'
                     '没有炮位时先设炮位，之后每次添加目标。用右键菜单可手动设置或转换标记。'
                     '非功能键需搭配 Ctrl、Shift、Alt 或 Win；F12 是游戏截图键。')

        def cancel_record():
            if not recording[0]:
                return
            recording[0] = False
            refresh_recording()

        def refresh_recording():
            try:
                record_button.configure(text='等待按键…' if recording[0] else '录制新快捷键')
                hotkey_help.configure(
                    text='正在录制快捷标点：请按新的按键或组合键，Esc 取消。'
                    if recording[0] else help_text)
            except tk.TclError:
                pass

        def start_record():
            if recording[0]:
                cancel_record()
                return
            if self.appearance_window is not window or not window.winfo_exists():
                return
            recording[0] = True
            refresh_recording()
            entry.focus_set()

        def reset_hotkey():
            cancel_record()
            default = dict(DEFAULT_HOTKEY)
            pending_hotkey[0] = default
            hotkey_text.set(default['label'])
            hotkey_help.configure(text=f'已恢复默认 {default["label"]}。点击保存后生效。')

        def on_key(event):
            if not recording[0]:
                return
            if event.keysym == 'Escape':
                cancel_record()
                return 'break'
            try:
                captured = hotkey_from_event(event)
            except ValueError as exc:
                hotkey_help.configure(text=str(exc))
                return 'break'
            if captured is None:
                return 'break'
            pending_hotkey[0] = captured
            hotkey_text.set(captured['label'])
            recording[0] = False
            refresh_recording()
            hotkey_help.configure(text=f'快捷标点已记录为 {captured["label"]}。点击保存后生效。')
            return 'break'

        row = ttk.Frame(panel)
        row.pack(fill='x', pady=(8, 3))
        ttk.Label(row, text='地图标点', width=12).pack(side='left')
        hotkey_text = tk.StringVar(value=pending_hotkey[0]['label'])
        entry = ttk.Entry(row, textvariable=hotkey_text, width=22, state='readonly', justify='center')
        entry.pack(side='left')
        record_button = ttk.Button(row, text='录制新快捷键', command=start_record)
        record_button.pack(side='left', padx=(8, 0))
        reset_button = ttk.Button(row, text='恢复 F8', command=reset_hotkey)
        reset_button.pack(side='left', padx=(6, 0))
        entry.bind('<KeyPress>', on_key)
        entry.bind('<FocusOut>', lambda event: cancel_record())
        hotkey_help = ttk.Label(panel, text=help_text, style='Muted.TLabel', wraplength=500)
        hotkey_help.pack(anchor='w', pady=(6, 12))
        footer = ttk.Frame(panel)
        footer.pack(fill='x')
        ttk.Button(footer, text='恢复默认颜色', command=reset).pack(side='left')
        ttk.Button(footer, text='保存', command=lambda: finish(True), style='Primary.TButton').pack(side='right')
        ttk.Button(footer, text='取消', command=lambda: finish(False)).pack(side='right', padx=6)
        window.protocol('WM_DELETE_WINDOW', lambda: finish(False))
        window.update_idletasks()
        x = max(0, self.root.winfo_rootx() + self.root.winfo_width() - window.winfo_reqwidth() - 24)
        y = max(0, self.root.winfo_rooty() + 100)
        window.geometry(f'+{x}+{y}')
        configure_titlebar(window)

    def setup_ui(self):
        configure_theme(self.root)
        s = ttk.Frame(self.root, padding=(14, 10, 14, 8))
        s.pack(fill='both', expand=True)
        header = self.header = ttk.Frame(s)
        header.pack(fill='x', pady=(0, 8))
        identity = ttk.Frame(header)
        identity.pack(side='left')
        ttk.Label(identity, text='Squad 地图计算器', style='Title.TLabel').pack(anchor='w')
        ttk.Label(identity, textvariable=self.hotkey_hint, style='Muted.TLabel').pack(anchor='w', pady=(1, 0))
        ttk.Button(header, text='设置', command=self.appearance_dialog).pack(side='right', padx=(6, 0))
        self.update_button = ttk.Button(header, text='更新数据', command=self.update_data, state='disabled')
        self.update_button.pack(side='right', padx=(6, 0))
        ttk.Button(header, text='更新记录', command=self.show_update_report).pack(side='right', padx=(6, 0))
        self.follow_button = ttk.Button(header, text='跟服 / 房间', command=self.follow_dialog)
        self.follow_button.pack(side='right', padx=(6, 0))
        self.follow_banner = ttk.Frame(s, style='Follow.TFrame', padding=(10, 4))
        ttk.Label(self.follow_banner, textvariable=self.follow_heading,
                  style='FollowTitle.TLabel').pack(side='left', padx=(0, 12))
        ttk.Button(self.follow_banner, text='停止跟随', command=self.stop_follow, style='Danger.TButton').pack(side='right')
        ttk.Label(self.follow_banner, textvariable=self.follow_summary,
                  style='FollowText.TLabel').pack(side='left', fill='x', expand=True)
        controls = ttk.Frame(s, style='Panel.TFrame', padding=(11, 8))
        controls.pack(fill='x', pady=(0, 8))
        row = ttk.Frame(controls, style='Panel.TFrame')
        row.pack(fill='x', pady=(0, 7))
        for label, var, width, attr, command in [
            ('地图', self.map_choice, 30, 'map_combo', self.choose_map),
            ('武器', self.weapon_choice, 19, 'weapon_combo', self.choose_weapon),
            ('弹种', self.shell_choice, 13, 'shell_combo', lambda e: self.refresh_plan())]:
            ttk.Label(row, text=label, style='PanelHeading.TLabel').pack(side='left', padx=(0, 6))
            box = ttk.Combobox(row, textvariable=var, state='readonly', width=width)
            box.pack(side='left', padx=(0, 14))
            box.bind('<<ComboboxSelected>>', command)
            setattr(self, attr, box)
        ttk.Checkbutton(row, text='识别截图地图名', variable=self.auto_map, style='Panel.TCheckbutton').pack(side='left')
        bar = ttk.Frame(controls, style='Panel.TFrame')
        bar.pack(fill='x', pady=(0, 7))
        ttk.Label(bar, text='定位', style='PanelHeading.TLabel').pack(side='left', padx=(0, 10))
        ttk.Button(bar, text='截图定位 · 3秒', command=self.capture, style='Primary.TButton').pack(side='left', padx=(0, 6))
        ttk.Button(bar, text='导入截图', command=self.load_image).pack(side='left', padx=(0, 6))
        ttk.Button(bar, text='清空截图', command=self.clear_image).pack(side='left')
        ttk.Button(bar, text='清空选点', command=self.clear_points, style='Danger.TButton').pack(side='right')
        tk.Frame(controls, background=BORDER, height=1).pack(fill='x', pady=(0, 7))
        modes = ttk.Frame(controls, style='Panel.TFrame')
        modes.pack(fill='x')
        for label, key in [('左键设炮位', 'm'), ('左键加目标', 't')]:
            ttk.Radiobutton(modes, text=label, value=key, variable=self.mode,
                            style='Mode.TRadiobutton').pack(side='left', padx=(0, 4))
        for index, (label, variable) in enumerate((('网格', self.show_grid), ('识别范围', self.show_region),
                                                 ('地形射程', self.show_range), ('散布范围', self.show_spread))):
            ttk.Checkbutton(modes, text=label, variable=variable, command=self.draw,
                            style='Panel.TCheckbutton').pack(side='left', padx=(12 if index == 0 else 6, 0))
        workspace = ttk.Frame(s)
        workspace.pack(fill='both', expand=True)
        self.target_results = TargetResultsPanel(workspace, self.select_target, self.copy_result,
                                                 self.delete_active_target, self.toggle_overlay)
        self.target_results.pack(side='right', fill='y', padx=(8, 0))
        map_shell = tk.Frame(workspace, background=BORDER, padx=1, pady=1)
        map_shell.pack(side='left', fill='both', expand=True)
        self.canvas = tk.Canvas(map_shell, background=MAP_BG, highlightthickness=0, cursor='arrow')
        self.grab_cursor = 'fleur'
        if sys.platform == 'win32':
            try:
                self.grab_cursor = create_grab_cursor(HOME/'.cache'/'cursors')
            except OSError:
                pass
        self.canvas.pack(fill='both', expand=True)
        self.canvas.bind('<Configure>', self.resize)
        self.canvas.bind('<ButtonPress-1>', self.press)
        self.canvas.bind('<B1-Motion>', self.motion)
        self.canvas.bind('<ButtonRelease-1>', self.release)
        self.canvas.bind('<ButtonPress-3>', self.pan_press)
        self.canvas.bind('<B3-Motion>', self.motion)
        self.canvas.bind('<ButtonRelease-3>', self.release)
        self.canvas.bind('<MouseWheel>', self.wheel)
        self.canvas.bind('<Motion>', self.track_pointer)
        self.canvas.bind('<Leave>', self.hide_pointer)
        navigation = tk.Frame(self.canvas, background=MAP_BG, padx=3, pady=3,
                              highlightthickness=1, highlightbackground=BORDER)
        navigation.place(relx=1, x=-12, y=12, anchor='ne')
        for column, (text, factor) in enumerate((('＋', 1.4), ('－', 1/1.4))):
            ttk.Button(navigation, text=text, style='MapZoom.TButton', width=3,
                       command=lambda f=factor: self.zoom(f)).grid(row=0, column=column,
                                                                  sticky='ew', padx=1, pady=1)
        for row, (text, command) in enumerate((('全图', self.fit_map), ('识别区域', self.fit_region)), 1):
            ttk.Button(navigation, text=text, command=command, style='MapNav.TButton').grid(
                row=row, column=0, columnspan=2, sticky='ew', padx=1, pady=1)
        self.map_progress_title = tk.StringVar(value='正在加载地图数据')
        self.map_progress_message = tk.StringVar(value='正在准备地图资源……')
        self.map_progress_percent = tk.StringVar(value='0%')
        self.map_progress_value = tk.DoubleVar(value=0)
        self.map_progress_frame = tk.Frame(
            self.canvas, background=PANEL, padx=18, pady=14,
            highlightthickness=1, highlightbackground=BORDER)
        tk.Label(self.map_progress_frame, textvariable=self.map_progress_title,
                 background=PANEL, foreground=TEXT,
                 font=('Microsoft YaHei UI', 11, 'bold')).pack(anchor='w')
        progress_row = tk.Frame(self.map_progress_frame, background=PANEL)
        progress_row.pack(fill='x', pady=(8, 6))
        tk.Label(progress_row, textvariable=self.map_progress_message,
                 background=PANEL, foreground=MUTED,
                 font=('Microsoft YaHei UI', 9)).pack(side='left', fill='x', expand=True)
        tk.Label(progress_row, textvariable=self.map_progress_percent,
                 background=PANEL, foreground=ACCENT,
                 font=('Microsoft YaHei UI', 9, 'bold')).pack(side='right', padx=(14, 0))
        ttk.Progressbar(self.map_progress_frame, variable=self.map_progress_value,
                        maximum=100, mode='determinate', length=340).pack(fill='x')
        info = ttk.Frame(s)
        info.pack(fill='x', pady=(7, 2))
        ttk.Label(info, textvariable=self.hotkey_status, style='Muted.TLabel').pack(side='left')
        ttk.Label(info, textvariable=self.data_status, style='Muted.TLabel').pack(side='right')
        footer = ttk.Frame(s)
        footer.pack(fill='x')
        ttk.Label(footer, textvariable=self.capture_status, style='Muted.TLabel').pack(side='right', padx=(10, 0))
        status_label = ttk.Label(footer, textvariable=self.status, style='Muted.TLabel', wraplength=950)
        status_label.pack(side='left', fill='x', expand=True)
        footer.bind('<Configure>', lambda event: status_label.configure(wraplength=max(200,event.width-235)))
        credits = ttk.Frame(s)
        credits.pack(fill='x', pady=(4, 0))
        credit = tk.Label(credits, text='数据来源于战术小队中文社区', background=BG, foreground=ACCENT,
                          cursor='hand2', font=('Microsoft YaHei UI', 9, 'underline'))
        credit.pack(side='left')
        credit.bind('<Button-1>', lambda event: webbrowser.open('https://www.squad.wiki/#/'))
        self.version_label = tk.Label(
            credits, text=f'当前版本 v{__version__} · 检查更新', background=BG, foreground=MUTED,
            cursor='hand2', font=('Microsoft YaHei UI', 9))
        self.version_label.pack(side='right')
        self.version_label.bind('<Button-1>', lambda event: self.check_app_update(manual=True))

    def load_catalog(self):
        def work():
            try:
                self.events.put(('catalog', 0, (self.store.catalog(), load_weapons(self.store))))
            except Exception as exc:
                self.events.put(('catalog_error', 0, str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def show_map_progress(self, title='正在加载地图数据'):
        self.map_progress_title.set(title)
        self.map_progress_message.set('正在准备地图资源……')
        self.map_progress_percent.set('0%')
        self.map_progress_value.set(0)
        self.map_progress_frame.place(relx=.5, rely=.5, anchor='center')
        self.map_progress_frame.lift()

    def update_map_progress(self, message, percent):
        percent = max(0, min(100, float(percent)))
        self.map_progress_message.set(message)
        self.map_progress_percent.set(f'{percent:.0f}%')
        self.map_progress_value.set(percent)

    def hide_map_progress(self):
        self.map_progress_frame.place_forget()

    @staticmethod
    def prepare_bundle(store, url, progress=None):
        def report(message, fraction):
            if progress:
                progress(message, int(round(max(0, min(1, fraction)) * 100)))

        report('正在加载高清底图', .03)
        meta, reference = store.reference(
            url, activity=lambda label: report(f'正在从 {label} 下载高清底图', .05))
        report('高清底图已加载', .45)

        def height_progress(message, done, total):
            fraction = done / total if total else 0
            report(message, .45 + .5 * fraction)

        height = load_height(store, meta, progress=height_progress)
        report('正在生成地图缩放缓存', .96)
        pyramid = RasterPyramid(Image.fromarray(cv2.cvtColor(reference, cv2.COLOR_BGR2RGB)))
        report('地图数据加载完成', 1)
        return meta, reference, height, pyramid

    def bundle(self, url, progress=None):
        slug = parse_url(url)[1]['map']
        store, bundles, lock = self.resources
        acquired = lock.acquire(blocking=False)
        if not acquired and progress:
            progress('正在等待上一项地图数据加载完成', 0)
        if not acquired:
            lock.acquire()
        try:
            if slug not in bundles:
                bundles[slug] = self.prepare_bundle(store, url, progress)
            return bundles[slug]
        finally:
            lock.release()

    def install_catalog(self, maps, weapons):
        self.maps, self.weapons = maps, weapons
        self.map_options = {f'{m.get("cn", m["slug"])} · {m["name"]}': m['slug'] for m in maps}
        self.weapon_options = {W_NAMES.get(w['name'], w['name']): w for w in weapons}
        self.map_combo['values'] = list(self.map_options)
        self.weapon_combo['values'] = list(self.weapon_options)
        wanted = parse_url(self.url)[1].get('w', 'Mortar')
        self.weapon_choice.set(next((k for k, w in self.weapon_options.items() if w['name'] == wanted),
                                    next(iter(self.weapon_options))))
        self.choose_weapon(preserve_shell=True)

    def update_data(self, automatic=False):
        if self.data_updating:
            return
        if not self.maps:
            self.update_button.configure(state='disabled')
            self.load_catalog()
            return
        self.data_updating = True
        self.update_button.configure(state='disabled')
        self.data_status.set('正在检查地图和武器数据……')
        active_url = self.url
        old_store = self.store
        def work():
            try:
                fresh = MapStore(old_store.directory)
                fresh.index, fresh.weapon_data = fresh.download_catalog()
                weapons = supported_weapons(fresh.weapon_data)
                if fresh.index == old_store.index and fresh.weapon_data == old_store.weapon_data:
                    self.events.put(('data_current', 0, None))
                    return
                # Prepare the current map before publishing the new catalog.
                # A failed download leaves the previous snapshot usable offline.
                slug = parse_url(active_url)[1]['map']
                bundles = {}
                if fresh.index != old_store.index and any(m['slug'] == slug for m in fresh.index['maps']):
                    bundles[slug] = self.prepare_bundle(fresh, active_url)
                fresh.update_report = compare_catalogs(old_store.index, fresh.index,
                                                       old_store.weapon_data, fresh.weapon_data, W_NAMES)
                fresh.commit_snapshot()
                self.events.put(('data_updated', 0, (fresh, weapons, bundles)))
            except Exception as exc:
                self.events.put(('data_error', 0, str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def finish_data_update(self, kind, data):
        self.data_updating = False
        self.update_button.configure(state='normal')
        if kind == 'data_error':
            self.data_status.set('更新失败 · 使用本地数据')
            self.status.set('数据更新失败：' + data)
            return
        if kind == 'data_updated':
            fresh, weapons, bundles = data
            map_changed = fresh.index != self.store.index
            # Workers retain the resource tuple they started with.
            self.store = fresh
            if map_changed:
                self.bundles = bundles
                self.bundle_lock = threading.RLock()
            self.resources = (self.store, self.bundles, self.bundle_lock)
            self.install_catalog(fresh.index['maps'], weapons)
            if map_changed:
                slug = parse_url(self.url)[1]['map']
                if slug not in self.map_options.values():
                    self.status.set('当前地图已从新索引移除，请从列表选择地图。')
                elif slug in bundles:
                    self.generation += 1
                    self.map_generation += 1
                    self.busy = False
                    self.end_drag()
                    self.cancel_pan_render()
                    self.cancel_zoom_render()
                    self.apply_map(bundles[slug])
                    self.draw()
                else:
                    self.load_map()
            if not map_changed or slug in self.map_options.values():
                self.status.set('地图及武器数据已更新。')
        if kind == 'data_updated':
            report = self.store.update_report
            self.data_status.set(f'已更新 · 地图 {len(report["maps"])} 项 · 武器 {len(report["weapons"])} 项')
            self.show_update_report()
        else:
            self.data_status.set('数据已是最新 · ' + str(self.store.index.get('build', '')))
        if self.follower.active and self.follow_target:
            self.apply_follow_map(*self.follow_target)

    def check_app_update(self, manual=False):
        if getattr(self, 'closed', False):
            return
        if self.app_update_checking:
            if manual:
                self.status.set('正在检查程序更新，请稍候。')
            return
        if self.available_update is not None:
            self.show_app_update_dialog()
            return
        self.app_update_checking = True
        if manual:
            self.version_label.configure(text=f'当前版本 v{__version__} · 正在检查…', foreground=MUTED)
            self.status.set('正在检查程序新版本……')

        def work():
            result = check_for_update(__version__)
            self.events.put(('app_update', 0, (result, manual)))

        threading.Thread(target=work, daemon=True).start()

    def finish_app_update(self, result, manual=False):
        self.app_update_checking = False
        if result.update is not None:
            update = self.available_update = result.update
            self.app_update_error = False
            self.app_update_percent = 0
            self.app_update_message_text = ''
            self.version_label.configure(text=f'发现新版本 v{update.version} · 查看', foreground=ACCENT)
            self.status.set(f'发现新版本 v{update.version}，可在程序内立即更新。')
            self.show_app_update_dialog()
            return
        self.version_label.configure(text=f'当前版本 v{__version__} · 检查更新', foreground=MUTED)
        if not manual:
            return
        if result.errors:
            self.status.set('暂时无法连接程序更新服务，请检查网络后重试。')
            messagebox.showwarning('无法检查更新',
                                   '暂时无法连接 Gitee 或 GitHub 更新服务。\n\n'
                                   '请检查网络连接后重试；已安装的程序可以继续正常使用。',
                                   parent=self.root)
        else:
            self.status.set(f'当前版本 v{__version__} 已是最新版本。')
            messagebox.showinfo('检查更新', f'当前版本 v{__version__} 已是最新版本。', parent=self.root)

    def _app_update_window_alive(self):
        window = getattr(self, 'app_update_window', None)
        try:
            return window is not None and window.winfo_exists()
        except tk.TclError:
            return False

    def _refresh_app_update_dialog(self):
        if not self._app_update_window_alive():
            return
        try:
            self.app_update_progressbar.configure(value=self.app_update_percent)
            self.app_update_message_label.configure(text=self.app_update_message_text)
            if self.app_update_installing:
                self.app_update_primary.configure(state='disabled', text='正在安装…')
            elif self.app_update_downloading:
                self.app_update_primary.configure(
                    state='disabled', text=f'正在下载 {self.app_update_percent}%')
            elif self.app_update_error:
                self.app_update_primary.configure(state='normal', text='重试更新')
            else:
                self.app_update_primary.configure(state='normal', text='立即更新')
        except tk.TclError:
            pass

    def show_app_update_dialog(self):
        update = self.available_update
        if update is None or getattr(self, 'closed', False):
            return
        if self._app_update_window_alive():
            existing = self.app_update_window
            existing.deiconify()
            existing.lift()
            existing.focus_force()
            return
        window = self.app_update_window = tk.Toplevel(self.root)
        window.title('发现程序新版本')
        window.configure(background=BG)
        window.transient(self.root)
        panel = ttk.Frame(window, padding=(20, 18))
        panel.pack(fill='both', expand=True)
        ttk.Label(panel, text='程序更新', style='Muted.TLabel').pack(anchor='w')
        ttk.Label(panel, text=f'发现新版本 v{update.version}',
                  font=('Microsoft YaHei UI', 16, 'bold')).pack(anchor='w', pady=(2, 0))
        ttk.Label(panel, text=f'{update.title}  ·  当前版本 v{__version__}',
                  style='Muted.TLabel').pack(anchor='w', pady=(3, 12))
        notes = tk.Text(panel, wrap='word', font=('Microsoft YaHei UI', 10),
                        height=max(5, min(11, len(update.notes) + 2)), padx=14, pady=12,
                        relief='flat', borderwidth=0, background=PANEL, foreground=TEXT,
                        highlightthickness=0, selectbackground=ACTIVE, selectforeground=TEXT)
        notes.pack(fill='both', expand=True)
        if update.notes:
            notes.insert('end', '\n'.join('· ' + note for note in update.notes))
        else:
            notes.insert('end', '本次更新包含问题修复与使用体验改进。')
        notes.configure(state='disabled')
        if not self.app_update_message_text:
            self.app_update_message_text = '点击“立即更新”后会在程序内下载并校验安装包，完成后自动安装并重启。'
        self.app_update_message_label = ttk.Label(
            panel, text=self.app_update_message_text, style='Muted.TLabel', wraplength=550)
        self.app_update_message_label.pack(anchor='w', pady=(10, 0))
        self.app_update_progressbar = ttk.Progressbar(
            panel, mode='determinate', maximum=100, value=self.app_update_percent)
        self.app_update_progressbar.pack(fill='x', pady=(8, 0))
        actions = ttk.Frame(panel)
        actions.pack(fill='x', pady=(10, 0))
        self.app_update_later = ttk.Button(actions, text='稍后提醒', command=window.destroy)
        self.app_update_later.pack(side='left')
        self.app_update_primary = ttk.Button(
            actions, text='立即更新', style='Primary.TButton', command=self.start_app_update)
        self.app_update_primary.pack(side='right', padx=(7, 0))
        self._refresh_app_update_dialog()
        window.protocol('WM_DELETE_WINDOW', window.destroy)
        window.update_idletasks()
        window.geometry('610x430')
        window.minsize(520, 350)
        x = max(0, self.root.winfo_rootx() + (self.root.winfo_width() - 610) // 2)
        y = max(0, self.root.winfo_rooty() + (self.root.winfo_height() - 430) // 2)
        window.geometry(f'+{x}+{y}')
        configure_titlebar(window)
        window.lift()
        window.focus_force()

    def start_app_update(self):
        update = getattr(self, 'available_update', None)
        if update is None or self.app_update_downloading or self.app_update_installing:
            return
        self.app_update_downloading = True
        self.app_update_error = False
        self.app_update_percent = 0
        self.app_update_message_text = '正在连接更新服务器…'
        self.app_update_generation += 1
        token = self.app_update_generation
        self._refresh_app_update_dialog()
        self.status.set(f'正在下载程序更新 v{update.version}……')
        self.version_label.configure(text=f'正在下载更新 v{update.version}…', foreground=ACCENT)

        last = {'time': 0.0, 'percent': -1}

        def report(done, total):
            percent = min(100, max(0, int(done * 100 / total))) if total else 0
            now = time.monotonic()
            if percent == last['percent'] or (percent != 100 and now - last['time'] < 0.08):
                return
            last.update(time=now, percent=percent)
            self.events.put(('app_update_progress', token, (done, total)))

        def work():
            try:
                path = download_update_package(update, HOME / 'updates', progress=report)
            except Exception as exc:
                self.events.put(('app_update_failed', token, str(exc)))
                return
            self.events.put(('app_update_ready', token, str(path)))

        threading.Thread(target=work, daemon=True).start()

    def handle_app_update_event(self, kind, data):
        update = getattr(self, 'available_update', None)
        if update is None or getattr(self, 'closed', False):
            return
        if kind == 'app_update_progress':
            done, total = data
            self.app_update_percent = min(100, max(0, int(done * 100 / total))) if total else 0
            self.app_update_message_text = (
                f'正在下载更新包… {done / 1048576:.1f} MB / {total / 1048576:.1f} MB'
                f'（{self.app_update_percent}%）')
            self.status.set(f'正在下载程序更新 v{update.version} · {self.app_update_percent}%')
            self.version_label.configure(
                text=f'正在下载更新 v{update.version} · {self.app_update_percent}%', foreground=ACCENT)
            self._refresh_app_update_dialog()
            return
        if kind == 'app_update_failed':
            self.app_update_downloading = False
            self.app_update_installing = False
            self.app_update_error = True
            self.app_update_message_text = f'更新失败：{data}'
            self._refresh_app_update_dialog()
            self.status.set('程序更新失败：' + data)
            self.version_label.configure(text=f'发现新版本 v{update.version} · 重试', foreground=ACCENT)
            parent = self.app_update_window if self._app_update_window_alive() else self.root
            messagebox.showwarning(
                '程序更新失败',
                f'{data}\n\n当前版本未受影响，可检查网络后点击“重试更新”。',
                parent=parent)
            return
        if kind != 'app_update_ready':
            return
        self.app_update_percent = 100
        self.app_update_message_text = '下载及校验完成，正在启动安装程序…'
        self._refresh_app_update_dialog()
        try:
            self.save()
            launch_update_installer(data)
        except Exception as exc:
            self.handle_app_update_event('app_update_failed', f'无法启动安装程序：{exc}')
            return
        self.app_update_downloading = False
        self.app_update_installing = True
        self.app_update_message_text = '安装程序已启动，程序将退出并自动重启到新版本。'
        self._refresh_app_update_dialog()
        self.status.set(f'正在安装 v{update.version}，完成后会自动重启……')
        self.version_label.configure(text=f'正在安装 v{update.version}…', foreground=ACCENT)
        self.root.after(350, self.close)

    def show_update_report(self):
        if self.update_report_window is not None and self.update_report_window.winfo_exists():
            self.update_report_window.destroy()
        window = self.update_report_window = tk.Toplevel(self.root)
        window.title('数据更新记录')
        window.configure(background=BG)
        window.transient(self.root)
        panel = ttk.Frame(window, padding=16)
        panel.pack(fill='both', expand=True)
        report = self.store.update_report
        if not report:
            ttk.Label(panel, text='暂无更新记录', font=('Microsoft YaHei UI', 13, 'bold')).pack(anchor='w')
            ttk.Label(panel, text='检测到新版地图或武器数据并成功更新后，这里会显示具体变化。',
                      wraplength=440).pack(anchor='w', pady=(10, 16))
        else:
            ttk.Label(panel, text=f'最近一次更新 · {report.get("time", "")}',
                      font=('Microsoft YaHei UI', 13, 'bold')).pack(anchor='w')
            ttk.Label(panel, text=f'地图索引版本  {report.get("old_build", "")} → {report.get("new_build", "")}',
                      wraplength=710).pack(anchor='w', pady=(4, 10))
            tabs = ttk.Notebook(panel)
            tabs.pack(fill='both', expand=True)
            for key, title in (('maps', '地图'), ('weapons', '武器及弹种')):
                records = report[key]
                page = ttk.Frame(tabs, padding=8)
                tabs.add(page, text=f'{title} ({len(records)})')
                text = tk.Text(page, wrap='word', font=('Microsoft YaHei UI', 10),
                               height=18, padx=12, pady=12, relief='flat', borderwidth=0,
                               background=PANEL, foreground=TEXT, highlightthickness=0,
                               selectbackground=ACTIVE, selectforeground=TEXT)
                scroll = ttk.Scrollbar(page, orient='vertical', command=text.yview)
                text.configure(yscrollcommand=scroll.set)
                scroll.pack(side='right', fill='y')
                text.pack(side='left', fill='both', expand=True)
                text.tag_configure('heading', font=('Microsoft YaHei UI', 10, 'bold'), foreground=ACCENT)
                if key == 'maps' and report['catalog']:
                    text.insert('end', '地图索引变更\n', 'heading')
                    text.insert('end', '\n'.join(report['catalog']) + '\n\n')
                if not records:
                    text.insert('end', f'{title}项目无变化。\n')
                for record in records:
                    text.insert('end', f'{record["kind"]} · {record["title"]}\n', 'heading')
                    if record['details']:
                        text.insert('end', '\n'.join('  ' + detail for detail in record['details']) + '\n')
                    text.insert('end', '\n')
                text.configure(state='disabled')
            window.geometry('790x570')
            window.minsize(560, 380)
        ttk.Button(panel, text='关闭', command=window.destroy).pack(anchor='e', pady=(10, 0))
        configure_titlebar(window)

    def follow_dialog(self):
        if getattr(self, 'follow_window', None) is not None and self.follow_window.winfo_exists():
            self.follow_window.lift()
            return
        window = self.follow_window = tk.Toplevel(self.root)
        window.withdraw()
        window.title('跟随服务器或房间')
        window.configure(background=BG)
        window.transient(self.root)
        panel = ttk.Frame(window, padding=16)
        panel.pack(fill='both', expand=True)
        current = ttk.Frame(panel, style='Follow.TFrame', padding=(12, 10))
        current.pack(fill='x', pady=(0, 16))
        actions = ttk.Frame(current, style='Follow.TFrame')
        actions.pack(fill='x')
        ttk.Label(actions, textvariable=self.follow_heading,
                  style='FollowTitle.TLabel').pack(side='left')
        self.dialog_stop_button = ttk.Button(actions, text='停止跟随', command=self.stop_follow,
                                             state='normal' if self.follower.active else 'disabled',
                                             style='Danger.TButton')
        self.dialog_stop_button.pack(side='right')
        self.dialog_favorite_button = ttk.Button(actions, text='收藏当前服务器',
                                                 command=self.toggle_current_favorite, state='disabled')
        self.dialog_favorite_button.pack(side='right', padx=(0, 8))
        ttk.Label(current, textvariable=self.follow_name, style='FollowText.TLabel',
                  font=('Microsoft YaHei UI', 10, 'bold'), wraplength=700).pack(anchor='w')
        ttk.Label(current, textvariable=self.follow_status, style='FollowText.TLabel',
                  wraplength=700).pack(anchor='w', pady=(4, 0))
        ttk.Label(panel, text='收藏的服务器').pack(anchor='w')
        favorite_row = ttk.Frame(panel)
        favorite_row.pack(fill='x', pady=(6, 8))
        self.favorite_table = ttk.Treeview(favorite_row, columns=('name','layer','players'),
                                           show='headings', selectmode='browse', height=4)
        for name, label, width in [('name','服务器',380), ('layer','地图 / 图层',200),
                                  ('players','人数',80)]:
            self.favorite_table.heading(name, text=label)
            self.favorite_table.column(name, width=width, anchor='w' if name != 'players' else 'center')
        favorite_scroll = ttk.Scrollbar(favorite_row, orient='vertical', command=self.favorite_table.yview)
        self.favorite_table.configure(yscrollcommand=favorite_scroll.set)
        favorite_scroll.pack(side='right', fill='y')
        self.favorite_table.pack(side='left', fill='both', expand=True)
        self.favorite_table.bind('<Double-1>', lambda e: self.follow_selected_favorite())
        self.favorite_table.bind('<<TreeviewSelect>>', lambda e: self.update_favorite_buttons())
        favorite_actions = ttk.Frame(panel)
        favorite_actions.pack(fill='x', pady=(0, 4))
        self.favorite_follow_button = ttk.Button(favorite_actions, text='跟随选中收藏',
                                                 command=self.follow_selected_favorite,
                                                 style='Primary.TButton', state='disabled')
        self.favorite_follow_button.pack(side='left')
        self.favorite_remove_button = ttk.Button(favorite_actions, text='取消收藏',
                                                 command=self.remove_selected_favorite, state='disabled')
        self.favorite_remove_button.pack(side='left', padx=(8, 0))
        ttk.Button(favorite_actions, text='刷新状态', command=self.refresh_favorite_servers).pack(side='right')
        ttk.Label(panel, textvariable=self.favorite_status, style='Muted.TLabel').pack(anchor='w', pady=(0, 8))
        tk.Frame(panel, background=BORDER, height=1).pack(fill='x', pady=(0, 12))
        ttk.Label(panel, text='搜索游戏服务器').pack(anchor='w')
        row = ttk.Frame(panel)
        row.pack(fill='x', pady=(6, 8))
        entry = ttk.Entry(row, textvariable=self.server_query)
        entry.pack(side='left', fill='x', expand=True)
        entry.bind('<Return>', lambda e: self.search_follow_servers())
        ttk.Button(row, text='搜索', command=self.search_follow_servers, style='Primary.TButton').pack(side='left', padx=(8, 0))
        table_row = ttk.Frame(panel)
        table_row.pack(fill='both', expand=True)
        self.server_table = ttk.Treeview(table_row, columns=('name','layer','players'),
                                         show='headings', selectmode='browse', height=6)
        for name, label, width in [('name','服务器',380), ('layer','地图 / 图层',200),
                                  ('players','人数',80)]:
            self.server_table.heading(name, text=label)
            self.server_table.column(name, width=width, anchor='w' if name != 'players' else 'center')
        scrollbar = ttk.Scrollbar(table_row, orient='vertical', command=self.server_table.yview)
        self.server_table.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        self.server_table.pack(side='left', fill='both', expand=True)
        self.server_table.bind('<Double-1>', lambda e: self.follow_selected_server())
        self.server_table.bind('<<TreeviewSelect>>', lambda e: self.update_favorite_buttons())
        ttk.Label(panel, textvariable=self.server_search_status, style='Muted.TLabel').pack(anchor='w', pady=4)
        search_actions = ttk.Frame(panel)
        search_actions.pack(fill='x')
        self.favorite_toggle_button = ttk.Button(search_actions, text='收藏选中',
                                                 command=self.toggle_favorite_selected, state='disabled')
        self.favorite_toggle_button.pack(side='left')
        ttk.Button(search_actions, text='跟随选中服务器', command=self.follow_selected_server,
                   style='Primary.TButton').pack(side='right')
        tk.Frame(panel, background=BORDER, height=1).pack(fill='x', pady=12)
        room_line = ttk.Frame(panel)
        room_line.pack(fill='x')
        ttk.Label(room_line, text='房间号或分享链接').pack(side='left')
        ttk.Entry(room_line, textvariable=self.room_code).pack(side='left', fill='x', expand=True, padx=8)
        ttk.Button(room_line, text='加入并跟随地图', command=self.join_follow_room).pack(side='left')
        ttk.Label(panel, textvariable=self.room_notice, wraplength=720, style='Muted.TLabel').pack(anchor='w', pady=7)
        footer = ttk.Frame(panel)
        footer.pack(fill='x', pady=(8, 0))
        ttk.Button(footer, text='关闭', command=self.close_follow_dialog).pack(side='right')
        window.protocol('WM_DELETE_WINDOW', self.close_follow_dialog)
        self.populate_favorite_table()
        self.populate_server_table()
        self.update_favorite_buttons()
        self.refresh_favorite_servers()
        window.update_idletasks()
        width = max(780, window.winfo_reqwidth())
        height = window.winfo_reqheight() + 12
        height = min(height, max(560, self.root.winfo_screenheight() - 120))
        x = max(0, self.root.winfo_rootx() + (self.root.winfo_width()-width)//2)
        y = max(0, self.root.winfo_rooty() + (self.root.winfo_height()-height)//2)
        window.minsize(width, min(height, 560))
        window.geometry(f'{width}x{height}+{x}+{y}')
        window.deiconify()
        configure_titlebar(window)
        entry.focus_set()

    def close_follow_dialog(self):
        self.room_join_window = None
        self.follow_window.destroy()
        self.follow_window = None

    def search_follow_servers(self):
        query = self.server_query.get().strip()
        if not query:
            self.server_search_status.set('请输入服务器名称的关键词。')
            return
        self.search_generation += 1
        token = self.search_generation
        self.server_search_status.set('正在搜索服务器……')
        def work():
            try:
                self.events.put(('server_results', token, search_servers(query)))
            except Exception as exc:
                self.events.put(('server_error', token, str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def show_server_results(self, kind, data):
        self.server_results = []
        if kind == 'server_error':
            self.server_search_status.set('搜索失败：' + data)
        else:
            self.server_results = [item for item in data if item.get('id')]
            self.server_search_status.set(f'找到 {len(self.server_results)} 台服务器。')
        self.populate_server_table()

    def populate_server_table(self):
        if not getattr(self, 'follow_window', None):
            return
        previous = self.server_table.selection()
        previous_index = previous[0] if previous else None
        self.server_table.delete(*self.server_table.get_children())
        self.server_table.tag_configure('following', background=FOLLOW, foreground=ACCENT)
        selected = None
        favorites = self.favorite_ids()
        for index, item in enumerate(self.server_results):
            active = (self.follower.active and self.follow_kind == 'server'
                      and str(item['id']) == self.follow_id)
            favorite = str(item['id']) in favorites
            self.server_table.insert('', 'end', iid=str(index),
                values=self.server_row(item, active, favorite),
                tags=('following',) if active else ())
            if active:
                selected = str(index)
        if selected is None and previous_index is not None and self.server_results:
            try:
                if 0 <= int(previous_index) < len(self.server_results):
                    selected = previous_index
            except ValueError:
                pass
        if selected is not None:
            self.server_table.selection_set(selected)
            self.server_table.see(selected)
        self.update_favorite_buttons()

    @staticmethod
    def server_row(item, active, favorite=False):
        prefix = '正在跟服 · ' if active else ''
        if favorite:
            prefix += '★ '
        return (prefix + item.get('name', ''),
                item.get('map', ''), f'{item.get("players","?")}/{item.get("max","?")}')

    def update_follow_result(self, server):
        if self.follow_kind != 'server':
            return
        for index, item in enumerate(self.server_results):
            if str(item['id']) == self.follow_id:
                item.update(server)
                if getattr(self, 'follow_window', None):
                    favorite = str(item['id']) in self.favorite_ids()
                    self.server_table.item(str(index), values=self.server_row(item, True, favorite))
                break
        changed = False
        for item in getattr(self, 'favorite_servers', []):
            if str(item['id']) == self.follow_id:
                if server.get('name'):
                    item['name'] = server['name']
                if 'map' in server:
                    item['map'] = server.get('map') or ''
                for key in ('players', 'max'):
                    if key in server:
                        item[key] = server[key]
                changed = True
        if changed:
            self.save_favorites()
            self.populate_favorite_table()

    def populate_favorite_table(self):
        if not getattr(self, 'follow_window', None):
            return
        table = getattr(self, 'favorite_table', None)
        if table is None or not table.winfo_exists():
            return
        favorites = getattr(self, 'favorite_servers', [])
        old_id = None
        selected = table.selection()
        if selected:
            try:
                old_id = str(favorites[int(selected[0])]['id'])
            except (ValueError, IndexError, KeyError):
                old_id = None
        table.delete(*table.get_children())
        table.tag_configure('following', background=FOLLOW, foreground=ACCENT)
        follower = getattr(self, 'follower', None)
        active_id = (str(self.follow_id)
                     if follower is not None and follower.active
                     and getattr(self, 'follow_kind', None) == 'server'
                     and getattr(self, 'follow_id', None) else None)
        errors = getattr(self, 'favorite_errors', {})
        select_index = None
        for index, item in enumerate(favorites):
            identifier = str(item['id'])
            active = active_id is not None and identifier == active_id
            name = ('正在跟服 · ' if active else '') + item.get('name', identifier)
            if identifier in errors:
                name += '  （状态暂不可用）'
            table.insert('', 'end', iid=str(index),
                         values=(name, item.get('map', ''),
                                 f'{item.get("players", "?")}/{item.get("max", "?")}'),
                         tags=('following',) if active else ())
            if old_id is not None and identifier == old_id:
                select_index = str(index)
        if select_index is not None:
            table.selection_set(select_index)
            table.see(select_index)
        self.update_favorite_buttons()

    def update_favorite_buttons(self):
        if not getattr(self, 'follow_window', None):
            return

        def widget(name):
            value = getattr(self, name, None)
            try:
                return value if value is not None and value.winfo_exists() else None
            except tk.TclError:
                return None

        favorites = getattr(self, 'favorite_servers', [])
        ids = self.favorite_ids()
        toggle = widget('favorite_toggle_button')
        if toggle is not None:
            text, state = '收藏选中', 'disabled'
            table = widget('server_table')
            selected = table.selection() if table is not None else ()
            if selected:
                try:
                    server = self.server_results[int(selected[0])]
                except (ValueError, IndexError):
                    server = None
                if server is not None:
                    favorite = str(server['id']) in ids
                    text, state = ('取消收藏' if favorite else '收藏选中'), 'normal'
            toggle.configure(text=text, state=state)
        current = widget('dialog_favorite_button')
        if current is not None:
            follower = getattr(self, 'follower', None)
            active = (follower is not None and follower.active
                      and getattr(self, 'follow_kind', None) == 'server'
                      and getattr(self, 'follow_id', None))
            if active:
                current.configure(text='取消收藏当前' if str(self.follow_id) in ids else '收藏当前服务器',
                                  state='normal')
            else:
                current.configure(text='收藏当前服务器', state='disabled')
        table = widget('favorite_table')
        has_selection = False
        if table is not None:
            selected = table.selection()
            if selected:
                try:
                    has_selection = 0 <= int(selected[0]) < len(favorites)
                except ValueError:
                    has_selection = False
        for name in ('favorite_follow_button', 'favorite_remove_button'):
            button = widget(name)
            if button is not None:
                button.configure(state='normal' if has_selection else 'disabled')

    def refresh_favorite_servers(self):
        favorites = list(getattr(self, 'favorite_servers', []))
        self.favorite_generation = getattr(self, 'favorite_generation', 0) + 1
        token = self.favorite_generation
        errors = getattr(self, 'favorite_errors', None)
        if errors is None:
            errors = self.favorite_errors = {}
        errors.clear()
        if not favorites:
            self.favorite_status.set('还没有收藏服务器。搜索后点“收藏选中”即可添加。')
            return
        self.favorite_status.set(f'正在刷新 {len(favorites)} 台收藏服务器……')

        def work(item):
            identifier = str(item['id'])
            try:
                server = MapFollower.server_state(identifier)
            except Exception as exc:
                self.events.put(('favorite_error', token, (identifier, str(exc))))
            else:
                self.events.put(('favorite_status', token, (identifier, server)))

        for item in favorites:
            threading.Thread(target=work, args=(item,), daemon=True).start()

    def apply_favorite_status(self, kind, data):
        identifier, payload = data
        favorites = getattr(self, 'favorite_servers', [])
        errors = getattr(self, 'favorite_errors', None)
        if errors is None:
            errors = self.favorite_errors = {}
        if kind == 'favorite_error':
            errors[identifier] = payload
        else:
            errors.pop(identifier, None)
            server = payload if isinstance(payload, dict) else {}
            for item in favorites:
                if str(item['id']) == identifier:
                    if server.get('name'):
                        item['name'] = server['name']
                    if 'map' in server:
                        item['map'] = server.get('map') or ''
                    for key in ('players', 'max'):
                        if key in server:
                            item[key] = server[key]
                    break
            self.save_favorites()
        self.populate_favorite_table()
        self.update_favorite_buttons()
        total = len(favorites)
        if not total:
            self.favorite_status.set('还没有收藏服务器。搜索后点“收藏选中”即可添加。')
            return
        failed = sum(1 for item in favorites if str(item['id']) in errors)
        if failed:
            self.favorite_status.set(f'已刷新 {total - failed}/{total} 台收藏服务器，{failed} 台暂时无法连接。')
        else:
            self.favorite_status.set(f'已刷新 {total} 台收藏服务器的状态。')

    def toggle_favorite_selected(self):
        table = getattr(self, 'server_table', None)
        selected = table.selection() if table is not None else ()
        if not selected:
            self.server_search_status.set('请先选中要收藏的服务器。')
            return
        try:
            server = self.server_results[int(selected[0])]
        except (ValueError, IndexError):
            self.server_search_status.set('请先选中要收藏的服务器。')
            return
        added = self.toggle_favorite(server)
        self.populate_server_table()
        if table is not None and table.exists(selected[0]):
            table.selection_set(selected[0])
            table.see(selected[0])
        self.populate_favorite_table()
        self.update_favorite_buttons()
        name = server.get('name') or str(server['id'])
        self.favorite_status.set(f'已收藏：{name}' if added else f'已取消收藏：{name}')

    def toggle_current_favorite(self):
        follower = getattr(self, 'follower', None)
        if (follower is None or not follower.active
                or getattr(self, 'follow_kind', None) != 'server'
                or not getattr(self, 'follow_id', None)):
            return
        identifier = str(self.follow_id)
        existing = next((item for item in getattr(self, 'favorite_servers', [])
                         if str(item['id']) == identifier), None)
        if existing is not None:
            added = self.toggle_favorite({'id': identifier})
            label = existing.get('name') or identifier
        else:
            server = next((item for item in getattr(self, 'server_results', [])
                           if str(item.get('id')) == identifier), None)
            if server is None:
                name = identifier
                try:
                    name = self.follow_name.get() or identifier
                except Exception:
                    pass
                server = {'id': identifier, 'name': name}
            added = self.toggle_favorite(server)
            label = server.get('name') or identifier
        self.populate_server_table()
        self.populate_favorite_table()
        self.update_favorite_buttons()
        self.favorite_status.set(f'已收藏：{label}' if added else f'已取消收藏：{label}')

    def follow_selected_favorite(self):
        table = getattr(self, 'favorite_table', None)
        selected = table.selection() if table is not None else ()
        favorites = getattr(self, 'favorite_servers', [])
        if not selected:
            self.favorite_status.set('请先选中一台收藏服务器。')
            return
        try:
            item = favorites[int(selected[0])]
        except (ValueError, IndexError):
            self.favorite_status.set('请先选中一台收藏服务器。')
            return
        self.start_follow('server', str(item['id']), item.get('name', str(item['id'])))
        self.close_follow_dialog()

    def remove_selected_favorite(self):
        table = getattr(self, 'favorite_table', None)
        selected = table.selection() if table is not None else ()
        favorites = getattr(self, 'favorite_servers', [])
        if not selected:
            return
        try:
            index = int(selected[0])
            item = favorites.pop(index)
        except (ValueError, IndexError):
            return
        self.save_favorites()
        self.populate_favorite_table()
        self.populate_server_table()
        self.update_favorite_buttons()
        self.favorite_status.set(f'已取消收藏：{item.get("name") or item["id"]}')

    def render_follow_status(self):
        active = self.follower.active
        if active:
            label = '正在跟服' if self.follow_kind == 'server' else '正在跟随房间'
            self.follow_heading.set('● ' + label)
            name, detail = self.follow_name.get(), self.follow_status.get()
            # Keep the main toolbar compact. The dialog retains the full name.
            if len(name) > 31:
                name = name[:30] + '…'
            if len(detail) > 62:
                detail = detail[:61] + '…'
            self.follow_summary.set(f'{name}  ·  {detail}')
            self.follow_button.configure(text='跟服 / 房间', style='FollowActive.TButton')
            if not self.follow_banner.winfo_manager():
                self.follow_banner.pack(fill='x', pady=(0, 8), after=self.header)
        else:
            self.follow_heading.set('未开启跟随')
            self.follow_name.set('')
            self.follow_button.configure(text='跟服 / 房间', style='TButton')
            self.follow_banner.pack_forget()
        if getattr(self, 'follow_window', None):
            self.dialog_stop_button.configure(state='normal' if active else 'disabled')
            self.update_favorite_buttons()

    def start_follow(self, kind, identifier, name):
        self.pending_follow = None
        if (self.follower.active and self.follow_kind == kind
                and self.follow_id == identifier):
            return
        self.follow_target = None
        self.follow_kind, self.follow_id = kind, identifier
        self.room_connected = False
        self.room_join_window = None
        self.follow_name.set(name)
        self.follow_status.set('正在连接，等待地图状态……')
        self.follower.start(kind, identifier)
        self.save_follow_config({'kind': kind, 'id': identifier, 'name': name,
                                 'query': self.server_query.get()})
        self.render_follow_status()
        self.populate_server_table()
        self.populate_favorite_table()

    def follow_selected_server(self):
        selected = self.server_table.selection()
        if not selected:
            self.server_search_status.set('请先选中服务器。')
            return
        server = self.server_results[int(selected[0])]
        self.start_follow('server', str(server['id']), server.get('name', ''))
        self.close_follow_dialog()

    def join_follow_room(self):
        import re
        code = self.room_code.get().strip().lower()
        if code.startswith('https://'):
            parts = urlsplit(code)
            if parts.hostname in ('squad.wiki', 'www.squad.wiki'):
                from urllib.parse import parse_qs
                query = parts.fragment.partition('?')[2] or parts.query
                code = parse_qs(query).get('room', [''])[0]
        if not re.fullmatch(r'[a-hj-km-np-z2-9]{6}', code):
            self.room_notice.set('请输入有效的六位房间号或 Squad Wiki 房间分享链接。')
            return
        self.room_notice.set('房间只同步地图，点位在本地保存。')
        self.start_follow('room', code, '房间 ' + code)
        if self.room_connected:
            self.close_follow_dialog()
        else:
            self.room_join_window = self.follow_window

    def stop_follow(self):
        self.follower.stop()
        self.pending_follow = None
        self.follow_target = None
        self.follow_kind = self.follow_id = None
        self.room_connected = False
        self.room_join_window = None
        self.save_follow_config(None)
        self.follow_status.set('已停止跟随')
        self.render_follow_status()
        self.populate_server_table()
        self.populate_favorite_table()

    def apply_follow_map(self, name, layer, room_slug):
        self.follow_target = (name, layer, room_slug)
        slug = resolve_map(self.maps, layer, room_slug)
        if not slug:
            self.status.set(f'{name} 的地图「{layer or room_slug}」暂无本地数据，可检查更新。')
            return
        changed = self.switch_map(slug)
        parts, params = parse_url(self.url)
        if layer:
            params['layer'] = layer
        else:
            params.pop('layer', None)
        self.url = urlunsplit((parts.scheme, parts.netloc, '/', '', '/tools/mortar?' + urlencode(params)))
        if changed:
            self.load_map()
        self.save()
        if not changed:
            self.status.set(f'跟随 {name} · {layer or room_slug}')


    def poll(self):
        if self.closed:
            return
        try:
            while True:
                kind, token, data = self.events.get_nowait()
                if kind == 'capture':
                    request = data if isinstance(data, dict) else {}
                    self.capture(hotkey=True, action=request.get('action'),
                                 cursor=request.get('cursor'))
                elif kind == 'hotkey_status':
                    self.hotkey_status.set(data)
                elif kind == 'catalog':
                    self.install_catalog(*data)
                    self.update_button.configure(state='normal')
                    self.data_status.set('本地数据 · ' + str(self.store.index.get('build', '')))
                    self.load_map()
                    self.restore_follow()
                    # 地图数据按需手动更新，启动时只使用本地缓存。
                elif kind == 'catalog_error':
                    self.status.set('资源列表加载失败，请检查网络后重启：' + data)
                    self.update_button.configure(state='normal')
                    self.data_status.set('资源列表加载失败')
                elif kind == 'app_update':
                    result, manual = data
                    self.finish_app_update(result, manual)
                elif kind in ('app_update_progress', 'app_update_ready', 'app_update_failed') and token == self.app_update_generation:
                    self.handle_app_update_event(kind, data)
                elif kind in ('data_current', 'data_updated', 'data_error'):
                    self.finish_data_update(kind, data)
                elif kind in ('follow_map', 'follow_status', 'follow_end', 'follow_joined') and token == self.follower.generation:
                    if kind == 'follow_map':
                        self.apply_follow_map(*data)
                    elif kind == 'follow_joined':
                        self.room_connected = True
                        if self.room_join_window is not None and self.room_join_window is self.follow_window:
                            self.close_follow_dialog()
                    elif kind == 'follow_status':
                        if data.get('name'):
                            self.follow_name.set(data['name'])
                        self.follow_status.set(data['detail'])
                        if data.get('server'):
                            self.update_follow_result(data['server'])
                        self.render_follow_status()
                    else:
                        self.stop_follow()
                        self.follow_status.set('跟随已结束：' + data)
                elif kind in ('server_results', 'server_error') and token == self.search_generation:
                    self.show_server_results(kind, data)
                elif kind in ('favorite_status', 'favorite_error') and token == getattr(self, 'favorite_generation', None):
                    self.apply_favorite_status(kind, data)
                elif kind in ('map', 'map_error') and token == self.map_generation:
                    if kind == 'map_error':
                        self.hide_map_progress()
                        self.status.set('地图资源加载失败：' + data)
                        if self.follower.active:
                            self.root.after(30000, lambda generation=token: self.retry_follow_map(generation))
                    else:
                        self.hide_map_progress()
                        self.apply_map(data)
                        self.fit_map()
                        self.status.set(
                            f'原图已加载，可直接选点。{self.hotkey_config["label"]} '
                            '会定位并在鼠标处自动标点：先炮位，后目标。' + self.height.description)
                elif kind == 'map_progress' and token == self.map_generation:
                    self.update_map_progress(*data)
                elif kind == 'caption' and token == self.generation:
                    self.check_caption(token, *data)
                elif kind in ('match', 'error') and token == self.generation:
                    self.busy = False
                    if kind == 'error':
                        self.pending_mark = None
                        self.status.set('识别未完成：' + data + '；可继续手动使用原图。')
                    else:
                        pending_mark = getattr(self, 'pending_mark', None)
                        self.pending_mark = None
                        bundle, registration, bounds, region, hint = data
                        slug = bundle[0]['slug']
                        self.map_generation += 1
                        if slug != parse_url(self.url)[1]['map'] and getattr(self, 'follower', None) and self.follower.active:
                            self.stop_follow()
                        if self.switch_map(slug) or not self.map_selected:
                            self.save()
                        self.map_selected = True
                        self.apply_map(bundle)
                        self.registration, self.map_bounds, self.last_region = registration, bounds, region
                        self.fit_region()
                        label = self.meta.get('cn') or self.meta['name']
                        if hint and hint.slug == slug:
                            version = ' ' + hint.version if hint.version else ''
                            message = f'识别到{label}{version}，地形已核对，已定位到截图范围。'
                        else:
                            message = f'已用当前地图「{label}」匹配地形并定位到截图范围。'
                        self.finish_pointer_mark(pending_mark, message)
        except queue.Empty:
            pass
        self.root.after(60, self.poll)

    def retry_follow_map(self, generation):
        if (not self.closed and self.follower.active and self.map_generation == generation
                and self.reference is None):
            self.load_map()

    def choose_map(self, event=None):
        slug = self.map_options.get(self.map_choice.get())
        if slug:
            if getattr(self, 'follower', None) and self.follower.active:
                self.stop_follow()
            self.map_selected = True
            if self.switch_map(slug):
                self.load_map()
                self.save()
            else:
                if self.busy:
                    self.generation += 1
                    self.busy = False
                    self.status.set('已保留手选地图。')
                if self.reference is None:
                    self.load_map()
                self.save()

    def switch_map(self, slug):
        old = parse_url(self.url)[1]['map']
        if old == slug:
            return False
        self.end_drag()
        self.cancel_pan_render()
        # A map switch starts a fresh fire plan.  Coordinates from another map
        # must never remain visible on the new reference image.
        self.plan.clear()
        self.other_plans.pop(old, None)
        self.other_plans.pop(slug, None)
        self.url = change_map_url(self.url, slug)
        self.map_choice.set(next(label for label, key in self.map_options.items() if key == slug))
        self.mode.set('t' if self.plan.mortar else 'm')
        self.sync_points()
        self.update_coords()
        return True

    def load_map(self):
        self.cancel_zoom_render()
        self.generation += 1
        self.map_generation += 1
        self.busy = False
        self.meta = self.reference = self.height = None
        self.registration = self.map_bounds = self.last_region = None
        token, url = self.map_generation, self.url
        slug = parse_url(url)[1]['map']
        for label, name in self.map_options.items():
            if name == slug:
                self.map_choice.set(label)
        self.draw()
        self.calculate()
        self.status.set('正在加载高清底图与高度数据，首次需要联网下载……')
        self.show_map_progress('正在加载 ' + self.map_choice.get())

        def report(message, percent):
            self.events.put(('map_progress', token, (message, percent)))

        def work():
            try:
                self.events.put(('map', token, self.bundle(url, report)))
            except Exception as exc:
                self.events.put(('map_error', token, str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def apply_map(self, bundle):
        self.meta, reference, self.height, self._raster_pyramid = bundle
        self.reference = self._raster_pyramid.source
        self.calculate()

    def choose_weapon(self, event=None, preserve_shell=False):
        weapon = self.weapon_options.get(self.weapon_choice.get())
        if weapon:
            shells = [sh['name'] for sh in weapon['shells']]
            self.shell_combo['values'] = shells
            if not preserve_shell or self.shell_choice.get() not in shells:
                self.shell_choice.set(shells[0])
            parts, params = parse_url(self.url)
            params['w'] = weapon['name']
            self.url = urlunsplit((parts.scheme, parts.netloc, '/', '', '/tools/mortar?' + urlencode(params)))
        self.calculate()
        self.draw()

    def calculate(self):
        self.sync_points()
        self.solutions = {}
        m = self.plan.mortar
        weapon = self.weapon_options.get(self.weapon_choice.get())
        shell = (next((s for s in weapon['shells'] if s['name'] == self.shell_choice.get()), weapon['shells'][0])
                 if weapon else None)
        self.minimum_range = shell.get('minDistance', 0) if shell else 0
        previous = getattr(self, '_range_inputs', None)
        if (previous is None or previous[0] != m or previous[1] is not weapon
                or previous[2] is not shell or previous[3] is not self.height):
            self._range_inputs = (m, weapon, shell, self.height)
            self.terrain_range = None
            if m and weapon and self.height:
                try:
                    meta = getattr(self, 'meta', None)
                    bounds = (0, meta['w'], 0, meta['h']) if meta else None
                    self.terrain_range = terrain_reach(weapon, shell, self.height, m, bounds)
                except ValueError:
                    pass
        if not m:
            self.result.set('在地图上右键设置炮位，再添加一个或多个目标')
            self.update_target_results(weapon)
            return
        if not self.plan.targets:
            if self.terrain_range is not None:
                extent = f'地形最远射程 {self.terrain_range[1]:.0f} 米'
                if self.minimum_range:
                    extent += f' · 最小距离 {self.minimum_range:.0f} 米'
            else:
                extent = '暂无地形射程数据'
            self.result.set(f'炮位已设置　　{extent}　　右键添加目标')
            self.update_target_results(weapon)
            return
        for target in self.plan.targets:
            t = target['position']
            dx, dy = t[0]-m[0], t[1]-m[1]
            entry = {'bearing': math.degrees(math.atan2(dx, -dy)) % 360,
                     'distance': math.hypot(dx, dy)}
            try:
                if not (weapon and self.height):
                    raise ValueError('等待高度和武器数据')
                entry.update(solve(weapon, shell, m, t, self.height.at(*m), self.height.at(*t)))
                entry['angle'] = self.angle_text(entry, weapon)
            except ValueError as exc:
                entry['error'] = str(exc)
            self.solutions[target['id']] = entry
        active = self.solutions.get(self.plan.active_id)
        if active:
            label = self.target_label(self.plan.active_id)
            text = (f'{label}　方向 {active["bearing"]:.1f}°　'
                    f'距离 {active["distance"]:.1f} 米　')
            if 'error' in active:
                text += active['error']
            else:
                text += (f'仰角 {active["angle"]}　高差 {active["dz"]:+.1f} 米　'
                         f'飞行 {active["tof"]:.1f} 秒')
                if 'spread_h' in active:
                    text += f'　散布 左右±{active["spread_h"]:.0f}m 前后±{active["spread_v"]:.0f}m'
            self.result.set(text)
        self.update_target_results(weapon)

    def update_target_results(self, weapon):
        unit = weapon.get('unit') if weapon else None
        labels = self.target_label_map()
        panel = getattr(self, 'target_results', None)
        if panel is not None:
            panel.update_results(self.plan, self.solutions, unit, self.terrain_range, labels)
        overlay = getattr(self, 'overlay', None)
        if overlay is not None:
            overlay.update_results(self.plan, self.solutions, unit, labels)

    @staticmethod
    def angle_text(result, weapon):
        unit = weapon['unit']
        precision = int(weapon.get('elevationPrecision', 0) or 0)
        if unit == 'mil':
            return f'{result["mil"]:.{precision}f} 密位'
        if unit == 'degMin':
            # squad.wiki floors the degree part, then rounds the remainder to
            # whole minutes. Keep negative angles in that same representation.
            degrees = result['elevation']
            whole = math.floor(degrees)
            minutes = math.floor((degrees - whole) * 60 + .5)
            return f'{whole}°{minutes:02d}′'
        return f'{result["elevation"]:.{max(1, precision)}f}°'

    def refresh_plan(self, persist=True):
        self.sync_points()
        self.update_coords()
        self.calculate()
        self.draw()
        if persist:
            self.save()

    def set_mortar(self, position):
        self.plan.mortar = tuple(position)
        self.mode.set('t')
        self.refresh_plan()

    def add_target(self, position):
        identifier = self.plan.add(position)
        self.refresh_plan()
        return identifier

    def target_label_map(self):
        return target_labels(self.plan.targets, getattr(self, 'meta', None))

    def target_label(self, identifier):
        return self.target_label_map().get(identifier, '—')

    def selected_mark_action(self):
        """Return the role of the next pointer mark from the current mode."""
        return ACTION_MORTAR if self.mode.get() == 'm' else ACTION_TARGET

    def select_target(self, identifier):
        if any(t['id'] == identifier for t in self.plan.targets):
            self.plan.active_id = identifier
            self.refresh_plan()

    def move_active_target(self, position):
        target = self.plan.active()
        if target:
            target['position'] = tuple(position)
            self.refresh_plan()

    def delete_target(self, identifier):
        self.plan.remove(identifier)
        self.refresh_plan()

    def delete_active_target(self):
        if self.plan.active_id is not None:
            self.delete_target(self.plan.active_id)

    def mortar_to_target(self):
        """Convert the current mortar marker into a target and restart the sequence."""
        if self.plan.mortar is None:
            return None
        position = self.plan.mortar
        self.plan.mortar = None
        identifier = self.plan.add(position)
        self.mode.set('m')
        self.refresh_plan()
        label = self.target_label(identifier)
        self.status.set(f'已将炮位转换为目标 {label}，下一处标点会先设置炮位。')
        return identifier

    def convert_target_to_mortar(self, identifier):
        """Convert an existing target into the mortar, confirming replacement."""
        target = next((item for item in self.plan.targets if item['id'] == identifier), None)
        if target is None:
            return False
        label = self.target_label(identifier)
        replacing = self.plan.mortar is not None
        if replacing and not messagebox.askyesno(
                '清除上一个炮位？',
                f'将目标 {label} 设为炮位会清除当前炮位，是否继续？',
                parent=self.root, default=messagebox.NO):
            self.status.set('已取消转换，炮位和目标保持不变。')
            return False
        position = target['position']
        self.plan.remove(identifier)
        self.plan.mortar = position
        self.mode.set('t')
        self.refresh_plan()
        if replacing:
            self.status.set(f'已将目标 {label} 设为新炮位，原炮位已清除，射程已重新计算。')
        else:
            self.status.set(f'已将目标 {label} 设为炮位，射程已重新计算。')
        return True

    def update_coords(self):
        labels = [f'{p[0]:.1f}, {p[1]:.1f}' if p else '未选择' for p in self.points.values()]
        self.coords.set(f'炮位 {labels[0]}　|　当前目标 {labels[1]}　|　共 {len(self.plan.targets)} 个目标')

    def set_image(self, image):
        self.image = image.convert('RGB')
        self.busy = False
        self.match()

    def capture(self, hotkey=False, action=None, cursor=None):
        if self.capture_pending:
            return
        if hotkey and action == ACTION_MARK:
            action = self.selected_mark_action()
        self.end_drag()
        self.capture_pending = True
        self.generation += 1
        self.busy = False
        self.registration = None
        self.pending_mark = None
        if hotkey and action == ACTION_TARGET:
            self.status.set('正在识别鼠标位置并添加目标……')
        elif hotkey and action == ACTION_MORTAR:
            self.status.set('正在识别鼠标位置并设置炮位……')
        else:
            self.status.set('正在截图定位……' if hotkey else '3 秒后截图，请切回游戏打开地图。')
        if action in MARK_ACTIONS:
            self.pending_mark = {'token': self.generation, 'action': action,
                                 'cursor': cursor, 'image_point': None}
        self.root.withdraw()
        if getattr(self, 'overlay', None) is not None:
            self.overlay.suspend()
        self.capture_after = self.root.after(180 if hotkey else 3000, self.finish_capture)

    def finish_capture(self):
        self.capture_after = None
        try:
            image = capture_monitor()
            pending = self.pending_mark
            if pending is not None and pending.get('cursor') is not None:
                bounds = foreground_monitor_bounds()
                pending['image_point'] = frame_point(pending['cursor'], bounds, image.size)
            self.set_image(image)
            self.capture_status.set(f'已截图定位 {datetime.now():%H:%M:%S}')
        except Exception as exc:
            self.pending_mark = None
            self.status.set('截图失败：' + str(exc))
        finally:
            self.capture_pending = False
            self.root.deiconify()
            self.root.lift()
            if getattr(self, 'overlay', None) is not None:
                self.overlay.resume()

    def load_image(self):
        path = filedialog.askopenfilename(filetypes=[('地图截图', '*.png *.jpg *.jpeg *.webp *.bmp')])
        if path:
            try:
                with Image.open(path) as im:
                    self.pending_mark = None
                    self.set_image(im.copy())
            except Exception as exc:
                self.status.set('图片读取失败：' + str(exc))

    def finish_pointer_mark(self, pending, located_message):
        """Add a target or mortar at the cursor after terrain matching succeeds."""
        if pending is None:
            self.status.set(located_message)
            return
        if pending.get('action') not in MARK_ACTIONS:
            self.status.set(located_message)
            return
        if pending.get('cursor') is None:
            self.status.set(located_message + '未能读取鼠标位置，未标点。')
            return
        point = pending.get('image_point')
        if point is None:
            self.status.set(located_message + '鼠标不在截取的显示器范围内，未标点。')
            return
        try:
            position = pointer_map_position(self.registration, self.map_bounds, point)
        except ValueError as exc:
            self.status.set(located_message + '未标点：' + str(exc))
            return
        if position is None:
            self.status.set(located_message + '鼠标不在可见地图内，仅定位视角。')
            return
        if pending['action'] == ACTION_MORTAR:
            self.set_mortar(position)
            message = f'已按鼠标位置设置炮位（{position[0]:.1f}, {position[1]:.1f}），射程已更新。'
            action_label = '炮位'
        else:
            identifier = self.add_target(position)
            label = self.target_label(identifier)
            message = (f'已按鼠标位置添加目标 {label}（{position[0]:.1f}, '
                       f'{position[1]:.1f}），可在原图拖动微调。')
            action_label = label
        self.status.set(message)
        self.capture_status.set(f'已按鼠标标记{action_label} {datetime.now():%H:%M:%S}')

    def match(self):
        if self.image is None:
            return
        self.generation += 1
        token = self.generation
        auto = self.auto_map.get()
        self.busy = True
        image = cv2.cvtColor(np.array(self.image), cv2.COLOR_RGB2BGR)
        self.status.set('正在识别地图名并匹配地形……' if auto else '正在匹配当前地图地形……')
        def work():
            try:
                hint = detect_caption(image, self.maps) if auto else None
                self.events.put(('caption', token, (image, hint, auto)))
            except Exception as exc:
                self.events.put(('error', token, str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def check_caption(self, token, image, hint, auto):
        url = self.url
        if hint and hint.slug != parse_url(url)[1]['map'] and self.map_selected:
            label = next(k for k,v in self.map_options.items() if v == hint.slug)
            version = ' ' + hint.version if hint.version else ''
            accepted = messagebox.askyesno(
                '是否切换地图？',
                f'当前地图：{self.map_choice.get()}\n截图可能是：{label}{version}\n\n'
                '是否核对地形并切换？选择“否”将保留当前地图、视角和点位。',
                parent=self.root, default=messagebox.NO)
            if token != self.generation or self.closed:
                return
            if not accepted:
                self.busy = False
                self.pending_mark = None
                self.status.set('未切换，已保留当前地图、视角和点位。')
                return
        self.status.set('正在核对地形，首次使用会下载地图资源……')
        def work():
            try:
                result = self.locate(image, url, hint, auto, token)
                if result:
                    self.events.put(('match', token, result))
            except Exception as exc:
                self.events.put(('error', token, str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def locate(self, image, url, hint, auto, token):
        candidates = [url]
        label = ''
        if hint:
            label = next(m.get('cn') or m['name'] for m in self.maps if m['slug'] == hint.slug)
            if hint.slug != parse_url(url)[1]['map']:
                candidates.insert(0, change_map_url(url, hint.slug))
        for candidate in candidates:
            if token != self.generation:
                return None
            try:
                bundle = self.bundle(candidate)
                meta, reference, *_ = bundle
                registration = register(image, reference, (meta['w'], meta['h']))
                bounds = map_view_bounds(image, reference, registration)
                region = reference_bounds(registration, bounds)
                return bundle, registration, bounds, region, hint
            except Exception as exc:
                if candidate != url:
                    reason = str(exc)
                    continue
                if len(candidates) > 1:
                    raise ValueError(f'文字疑似「{label}」，未换图（{reason}）。请手选地图或重拍。') from exc
                if auto and not hint:
                    raise ValueError(f'未读到明确地图名。请手选地图或保留右下角文字重拍。{exc}') from exc
                raise

    def clear_points(self):
        self.plan.clear()
        self.sync_points()
        self.markers.clear()
        self.end_drag()
        self.mode.set('m')
        self.update_coords()
        self.calculate()
        self.draw()
        self.save()
        self.status.set('选点已清空。请在原图上重新选择炮位和目标。')

    def clear_image(self):
        self.generation += 1
        self.busy = False
        if self.capture_after is not None:
            self.root.after_cancel(self.capture_after)
            self.capture_after = None
        if self.capture_pending:
            self.root.deiconify()
            if getattr(self, 'overlay', None) is not None:
                self.overlay.resume()
        self.capture_pending = False
        self.pending_mark = None
        self.image = self.registration = self.map_bounds = self.last_region = None
        self.clear_points()
        self.capture_status.set('截图已清空；原图可继续使用')

    def resize(self, event):
        self.cancel_zoom_render()
        self.viewport.width, self.viewport.height = max(1, event.width), max(1, event.height)
        self.draw()

    def fit_map(self):
        self.cancel_zoom_render()
        if self.reference is not None:
            iw,ih = self.reference.size
            self.viewport.fit((0, 0, iw, ih))
            self.draw()

    def fit_region(self):
        self.cancel_zoom_render()
        if self.last_region:
            self.viewport.fit(self.last_region)
            self.draw()
        else:
            self.status.set('还没有识别范围。在游戏里打开地图并按 F8。')

    def zoom(self, factor, x=None, y=None):
        if self.reference is not None:
            self.cancel_pan_render()
            self.viewport.zoom(factor, x, y)
            self._zoom_interacting=True
            # Apply every input to the camera, but render only the latest camera
            # once per frame. Obsolete wheel frames never queue up behind input.
            if getattr(self,'_zoom_frame_after',None) is None:
                self._zoom_frame_after=self.root.after(16,self.flush_zoom_frame)
            if getattr(self,'_zoom_settle_after',None) is not None:
                self.root.after_cancel(self._zoom_settle_after)
            self._zoom_settle_after=self.root.after(140,self.finish_zoom)

    def flush_zoom_frame(self):
        self._zoom_frame_after=None
        if not getattr(self,'closed',False):
            self.draw()

    def finish_zoom(self):
        self.cancel_zoom_render()
        if not getattr(self,'closed',False):
            self.draw()

    def cancel_zoom_render(self):
        for name in ('_zoom_frame_after','_zoom_settle_after'):
            identifier=getattr(self,name,None)
            if identifier is not None:
                self.root.after_cancel(identifier)
                setattr(self,name,None)
        self._zoom_interacting=False

    def wheel(self, event):
        if self.drag is not None:
            return
        if event.delta:
            self._pointer_position = (event.x, event.y)
            self.zoom(1.2 if event.delta > 0 else 1/1.2, event.x, event.y)

    def screen_position(self, point):
        iw, ih = self.reference.size
        return self.viewport.to_screen(point[0] / self.meta['w'] * iw,
                                       point[1] / self.meta['h'] * ih)

    def grid_cell_size(self):
        cell = float((self.meta.get('grid') or {}).get('cell', 300))
        return cell if cell > 0 else 300

    def digit_image(self, digit):
        cache = getattr(self, '_digit_images', None)
        if cache is None:
            cache = self._digit_images = {}
        image = cache.get(digit)
        if image is None:
            sprite = Image.new('RGBA', (24, 24), (0, 0, 0, 0))
            draw = ImageDraw.Draw(sprite)
            try:
                font = ImageFont.truetype(r'C:\Windows\Fonts\msyhbd.ttc', 11)
            except Exception:
                font = ImageFont.load_default()
            draw.text((2, 1), str(digit), font=font, fill=(255, 255, 255, 140))
            image = ImageTk.PhotoImage(sprite, master=self.root)
            cache[digit] = image
        return image

    def draw_grid(self, padding):
        v = self.viewport
        width, height = self.meta['w'], self.meta['h']
        offset_x, offset_y = grid_offset(self.meta.get('slug'))
        iw, ih = self.reference.size
        left, top = v.to_screen(0, 0)
        scale_x, scale_y = iw*v.scale/width, ih*v.scale/height
        cell = self.grid_cell_size()
        right, bottom = left+width*scale_x, top+height*scale_y
        if right <= -padding or bottom <= -padding or left >= v.width+padding or top >= v.height+padding:
            return
        levels = grid_levels(cell, min(scale_x, scale_y))
        styles = (
            {'fill':'#a9b5a6', 'width':1},
            {'fill':'#879485', 'width':1, 'dash':(7,5)},
            {'fill':'#768375', 'width':1, 'dash':(1,5)},
        )
        for step_index in range(len(levels)-1, -1, -1):
            step = levels[step_index]
            options = styles[min(step_index, len(styles)-1)]
            for x in visible_lines(left, scale_x, width, step, -padding, v.width+padding,
                                   step_index > 0, offset_x):
                self.canvas.create_line(x,max(-padding,top),x,min(v.height+padding,bottom), **options)
            for y in visible_lines(top, scale_y, height, step, -padding, v.height+padding,
                                   step_index > 0, offset_y):
                self.canvas.create_line(max(-padding,left),y,min(v.width+padding,right),y, **options)
        subcell = cell/3
        if (len(levels) > 1 and subcell * min(scale_x, scale_y) >= 40
                and not getattr(self,'_zoom_interacting',False)):
            columns = math.ceil((width + offset_x) / subcell)
            rows = math.ceil((height + offset_y) / subcell)
            first_col = max(0, int(math.floor((-padding-left)/(subcell*scale_x) + offset_x/subcell)))
            last_col = min(columns-1, int(math.floor((v.width+padding-left)/(subcell*scale_x) + offset_x/subcell)))
            first_row = max(0, int(math.floor((-padding-top)/(subcell*scale_y) + offset_y/subcell)))
            last_row = min(rows-1, int(math.floor((v.height+padding-top)/(subcell*scale_y) + offset_y/subcell)))
            for col in range(first_col, last_col+1):
                x = left + (col*subcell-offset_x)*scale_x
                for row in range(first_row, last_row+1):
                    y = top + (row*subcell-offset_y)*scale_y
                    self.canvas.create_image(x+3, y+2, image=self.digit_image(keypad_digit(col,row)),
                                             anchor='nw')

    def draw_scale_bar(self, replace=False):
        if replace:
            self.canvas.delete('scale_bar')
        if self.reference is None:
            return
        v = self.viewport
        width, height = self.meta['w'], self.meta['h']
        iw, ih = self.reference.size
        scale_x, scale_y = iw*v.scale/width, ih*v.scale/height
        cell = self.grid_cell_size()
        levels = scale_bar_levels(cell, min(scale_x, scale_y))
        row_height = 22
        x1 = v.width-18
        bottom = v.height-18
        for row, step in enumerate(reversed(levels)):
            y = bottom-(len(levels)-1-row)*row_height
            x0 = x1-step*scale_x
            self.canvas.create_line(x0, y, x1, y, fill='#f4f7ef', width=2, tags=('scale_bar',))
            self.canvas.create_line(x0, y-5, x0, y+5, fill='#f4f7ef', width=2, tags=('scale_bar',))
            self.canvas.create_line(x1, y-5, x1, y+5, fill='#f4f7ef', width=2, tags=('scale_bar',))
            label = f'{step:.0f} m' if abs(step-round(step)) < .05 else f'{step:.1f} m'
            self.canvas.create_text(x0-6, y, text=label, anchor='e', fill='#f4f7ef',
                                    font=('Microsoft YaHei UI',8,'bold'), tags=('scale_bar',))

    def draw_grid_axes(self, replace=False):
        if replace:
            self.canvas.delete('grid_axes')
        if self.reference is None or not self.show_grid.get():
            return
        v = self.viewport
        width, height = self.meta['w'], self.meta['h']
        offset_x, offset_y = grid_offset(self.meta.get('slug'))
        iw, ih = self.reference.size
        left, top = v.to_screen(0, 0)
        scale_x, scale_y = iw*v.scale/width, ih*v.scale/height
        cell = self.grid_cell_size()
        right,bottom = left+width*scale_x,top+height*scale_y
        if right <= 0 or bottom <= 0 or left >= v.width or top >= v.height:
            return
        axis_left, axis_top = max(0,left), max(0,top)
        axis_right, axis_bottom = min(v.width,right), min(v.height,bottom)
        labels_above = top >= 20
        labels_left = left >= 24
        label_y = top-10 if labels_above else axis_top+11
        label_x = left-12 if labels_left else axis_left+12

        def label(x, y, text):
            half_width = max(8, 4*len(text)+4)
            self.canvas.create_rectangle(x-half_width,y-9,x+half_width,y+9,
                                         fill='#24332b',outline='',tags=('grid_axes',))
            self.canvas.create_text(x,y,text=text,fill='#edf3e8',font=('Microsoft YaHei UI',9,'bold'),
                                    tags=('grid_axes',))

        if axis_bottom-axis_top >= 22:
            for index, center in visible_cells(left,scale_x,width,v.width,cell,offset_x):
                if labels_above or labels_left or center-axis_left >= 20:
                    label(center,label_y,column_name(index))
        if axis_right-axis_left >= 22:
            for index, center in visible_cells(top,scale_y,height,v.height,cell,offset_y):
                if labels_above or labels_left or center-axis_top >= 20:
                    label(label_x,center,str(index+1))

    def track_pointer(self, event):
        if self.drag is not None:
            return
        self._pointer_position = (event.x,event.y)
        self.draw_pointer_coordinate()

    def hide_pointer(self, event=None):
        self._pointer_position = None
        if getattr(self,'_pointer_items',None) is not None:
            self.canvas.delete('pointer_coordinate')
            self._pointer_items = None

    def draw_pointer_coordinate(self):
        position = getattr(self,'_pointer_position',None)
        if self.reference is None or position is None:
            return
        v = self.viewport
        x,y = position
        metres = self.map_position(x,y)
        if not (0 <= metres[0] < self.meta['w'] and 0 <= metres[1] < self.meta['h']):
            if getattr(self,'_pointer_items',None) is not None:
                self.canvas.delete('pointer_coordinate')
                self._pointer_items = None
            return
        offset_x, offset_y = grid_offset(self.meta.get('slug'))
        coordinate = keypad_coordinate(*metres, cell=self.grid_cell_size(),
                                       offset_x=offset_x, offset_y=offset_y)
        if getattr(self,'_pointer_items',None) is None:
            background = self.canvas.create_rectangle(0,0,0,0,fill='#24332b',outline='#738679',
                                                      tags=('pointer_coordinate',))
            text = self.canvas.create_text(0,0,anchor='nw',fill='#f3f6ed',
                                           font=('Microsoft YaHei UI',10,'bold'),tags=('pointer_coordinate',))
            self._pointer_items = (background,text)
        background,text = self._pointer_items
        self.canvas.itemconfigure(text,text=coordinate)
        self.canvas.coords(text,0,0)
        left,top,right,bottom = self.canvas.bbox(text)
        width,height = right-left+8,bottom-top+6
        label_x = x+16 if x+16+width <= v.width else x-width-12
        label_y = y+18 if y+18+height <= v.height else y-height-12
        label_x,label_y = max(0,label_x),max(0,label_y)
        self.canvas.coords(background,label_x,label_y,label_x+width,label_y+height)
        self.canvas.coords(text,label_x+4,label_y+3)
        self.canvas.tag_raise(background)
        self.canvas.tag_raise(text)

    def marker_scale(self):
        """Shrink symbols at overview zoom, settle near full size when working."""
        if self.reference is None:
            return .7
        v = self.viewport
        iw, ih = self.reference.size
        fit = .94 * min(v.width / max(1, iw), v.height / max(1, ih))
        if fit <= 0:
            return .7
        steps = math.log2(max(.01, v.scale / fit))
        return max(.32, min(.72, .38 + .17 * steps))

    def marker_hit_radius(self, base):
        return max(10.0, base * self.marker_scale())

    def draw_map_text(self, x, y, text, color, anchor='center'):
        label = self.canvas.create_text(x, y, text=text, fill=color, anchor=anchor,
                                        justify='center', font=('Microsoft YaHei UI', 9, 'bold'))
        left, top, right, bottom = self.canvas.bbox(label)
        self.canvas.create_rectangle(left-2, top-1, right+2, bottom+1,
                                     fill='#17201d', outline='')
        self.canvas.tag_raise(label)

    def draw_spread(self, position, solution, color):
        bearing = math.radians(solution['bearing'])
        forward = (math.sin(bearing), -math.cos(bearing))
        sideways = (math.cos(bearing), math.sin(bearing))
        points = []
        for angle in np.linspace(0, 2*math.pi, 64, endpoint=False):
            along = solution['spread_v'] * math.cos(angle)
            across = solution['spread_h'] * math.sin(angle)
            point = (position[0] + along*forward[0] + across*sideways[0],
                     position[1] + along*forward[1] + across*sideways[1])
            points.extend(self.screen_position(point))
        self.canvas.create_polygon(*points, fill='', outline=color, width=2)

    def draw(self):
        self.canvas.delete('all')
        self._pointer_items = None
        v = self.viewport
        appearance = getattr(self, 'appearance', DEFAULT_APPEARANCE)
        if self.reference is None:
            self._scene_camera = None
            self.canvas.create_text(v.width/2, v.height/2, text='加载原版地图与高度数据',
                                    fill=MUTED, font=('Microsoft YaHei UI', 20))
            return
        iw, ih = self.reference.size
        fast=getattr(self,'_zoom_interacting',False)
        padding = 48 if fast else 512
        if (not self.pan_buffer_covers_view()
                or (not fast and getattr(self,'_base_quality',None)=='fast')):
            a,b = v.to_image(-padding,-padding),v.to_image(v.width+padding,v.height+padding)
            x0,y0 = max(0,int(a[0])),max(0,int(a[1]))
            x1,y1 = min(iw,int(np.ceil(b[0]))),min(ih,int(np.ceil(b[1])))
            self._base_box = None
            if x1 > x0 and y1 > y0:
                size = (max(1,round((x1-x0)*v.scale)),max(1,round((y1-y0)*v.scale)))
                pyramid=getattr(self,'_raster_pyramid',None)
                if pyramid is None or pyramid.source is not self.reference:
                    pyramid=self._raster_pyramid=RasterPyramid(self.reference)
                self.preview = ImageTk.PhotoImage(pyramid.render((x0,y0,x1,y1),size,fast=fast))
                self._base_reference,self._base_scale = self.reference,v.scale
                self._base_box = (x0,y0,x1,y1)
                self._base_quality='fast' if fast else 'fine'
        if getattr(self,'_base_box',None) and self._base_reference is self.reference:
            x0,y0,_,_ = self._base_box
            self.canvas.create_image(*v.to_screen(x0,y0), anchor='nw', image=self.preview)
        mortar = self.plan.mortar
        if mortar and self.show_range.get():
            if self.terrain_range is not None and self.terrain_range[1] > 0:
                boundary, _ = self.terrain_range
                points = [coordinate for point in boundary for coordinate in self.screen_position(point)]
                self.canvas.create_polygon(*points, fill='', outline=appearance['range'], width=3, dash=(18,8))
            if self.minimum_range:
                mx, my = self.screen_position(mortar)
                rx = self.minimum_range / self.meta['w'] * iw * v.scale
                ry = self.minimum_range / self.meta['h'] * ih * v.scale
                self.canvas.create_oval(mx-rx, my-ry, mx+rx, my+ry,
                                        outline=appearance['minimum_range'], dash=(4,4))
        if self.show_grid.get():
            self.draw_grid(padding)
        if self.last_region and self.show_region.get():
            x0,y0,x1,y1 = self.last_region
            self.canvas.create_rectangle(*v.to_screen(x0,y0), *v.to_screen(x1,y1), outline='#24b9ac', width=2, dash=(8,5))
        icon_scale = self.marker_scale()
        label_offset = 20 * icon_scale + 3
        target_labels = self.target_label_map()
        colors = ['#ffbf69','#73c8ff','#dcabff','#ff8fa3','#a7df83','#f3dd6a']
        distance_labels = []
        for target in self.plan.targets:
            if mortar:
                x,y = self.screen_position(target['position'])
                mx,my = self.screen_position(mortar)
                color = colors[(target['id']-1) % len(colors)]
                entry = self.solutions.get(target['id'])
                if entry and 'spread_h' in entry and self.show_spread.get():
                    self.draw_spread(target['position'], entry, appearance['target'])
                if entry and 'error' in entry:
                    color = '#e38c89'
                self.canvas.create_line(mx,my,x,y,fill=color,width=2,arrow=tk.LAST,
                                        dash=() if target['id'] == self.plan.active_id else (5,3))
                if entry:
                    distance_labels.append(((mx+x)/2, (my+y)/2, f'{entry["distance"]:.0f}m', color))
        for label in distance_labels:
            self.draw_map_text(*label)
        if mortar:
            x,y = self.screen_position(mortar)
            draw_mortar(self.canvas,x,y,icon_scale,color=appearance['mortar'])
            self.draw_map_text(x,y+label_offset,'炮位',appearance['mortar'],anchor='n')
        for target in self.plan.targets:
            identifier = target['id']
            x,y = self.screen_position(target['position'])
            color = appearance['target']
            entry = self.solutions.get(identifier)
            has_spread = entry and 'spread_h' in entry and self.show_spread.get()
            draw_target(self.canvas,x,y,color,identifier == self.plan.active_id and not has_spread,icon_scale)
            self.draw_map_text(x,y-label_offset,target_labels.get(identifier,'—'),color,anchor='s')
            if entry:
                angle = entry.get('angle', '—').replace(' 密位', '')
                text = f'{entry["bearing"]:.1f}°  {angle}'
                self.draw_map_text(x,y+label_offset,text,color,anchor='n')
        self.draw_grid_axes()
        self.draw_scale_bar()
        self.draw_pointer_coordinate()
        self._scene_camera = self.camera_state()
        self._scene_reference = self.reference

    def camera_state(self):
        v = self.viewport
        return (v.width,v.height,v.cx,v.cy,v.scale)

    def pan_buffer_covers_view(self):
        v = self.viewport
        box = getattr(self,'_base_box',None)
        if (not box or getattr(self,'_base_reference',None) is not self.reference
                or getattr(self,'_base_scale',None) != v.scale):
            return False
        iw,ih = self.reference.size
        a,b = v.to_image(0,0),v.to_image(v.width,v.height)
        x0,y0 = max(0,a[0]),max(0,a[1])
        x1,y1 = min(iw,b[0]),min(ih,b[1])
        if x1 <= x0 or y1 <= y0:
            return True
        return box[0] <= x0 and box[1] <= y0 and box[2] >= x1 and box[3] >= y1

    def pan_scene(self, dx, dy):
        if not dx and not dy:
            return
        before = self.camera_state()
        self.viewport.pan(dx,dy)
        if (getattr(self,'_scene_camera',None) != before
                or getattr(self,'_scene_reference',None) is not self.reference):
            self.draw()
            return
        # Tk moves the retained bitmap, markers, labels, grid and range rings as
        # one scene. There is no PIL resize, image upload, or solving per event.
        self.canvas.move('all',dx,dy)
        if self.show_grid.get():
            self.draw_grid_axes(replace=True)
        self.draw_scale_bar(replace=True)
        self.draw_pointer_coordinate()
        self._scene_camera = self.camera_state()
        if not self.pan_buffer_covers_view() and getattr(self,'_pan_render_after',None) is None:
            self._pan_render_after = self.root.after(16,self.finish_pan_render)

    def finish_pan_render(self):
        self._pan_render_after = None
        if not getattr(self,'closed',False):
            self.draw()

    def cancel_pan_render(self):
        if getattr(self,'_pan_render_after',None) is not None:
            self.root.after_cancel(self._pan_render_after)
            self._pan_render_after = None

    def end_drag(self):
        drag, self.drag = self.drag, None
        if drag and drag['moved'] and not drag['marker']:
            self.canvas.configure(cursor='arrow')
        return drag

    def press(self, event):
        self.hide_pointer()
        self.end_drag()
        if getattr(self,'_zoom_interacting',False):
            self.finish_zoom()
        self.drag = {'start': (event.x,event.y), 'last': (event.x,event.y),
                     'moved':False, 'pan':False, 'marker':None}
        if self.reference is None or self.capture_pending:
            return
        hit = self.hit_marker(event.x,event.y)
        if hit:
            kind, identifier = hit
            self.drag['marker'] = hit
            if kind == 'target':
                self.plan.active_id = identifier
                position = self.plan.active()['position']
            else:
                position = self.plan.mortar
            mouse = self.map_position(event.x,event.y)
            self.drag['offset'] = (position[0]-mouse[0],position[1]-mouse[1])
            self.refresh_plan(persist=False)

    def pan_press(self, event):
        self.hide_pointer()
        self.end_drag()
        if getattr(self,'_zoom_interacting',False):
            self.finish_zoom()
        # A right press always belongs to map panning / the context menu, even
        # if it begins on a marker. Only a left press can move a marker.
        self.drag = {'start': (event.x,event.y), 'last': (event.x,event.y),
                     'moved':False, 'pan':True, 'marker':None}

    def map_position(self, x, y):
        px,py = self.viewport.to_image(x,y)
        iw,ih = self.reference.size
        return (px/iw*self.meta['w'],py/ih*self.meta['h'])

    def hit_marker(self, x, y):
        candidates = []
        mortar_radius = self.marker_hit_radius(20)
        target_radius = self.marker_hit_radius(19)
        if self.plan.mortar:
            sx,sy = self.screen_position(self.plan.mortar)
            distance = math.hypot(x-sx,y-sy)
            if distance <= mortar_radius:
                candidates.append((distance,1,'mortar',None))
        for target in self.plan.targets:
            sx,sy = self.screen_position(target['position'])
            distance = math.hypot(x-sx,y-sy)
            if distance <= target_radius:
                candidates.append((distance,0 if target['id']==self.plan.active_id else 2,'target',target['id']))
        if not candidates:
            return None
        _,_,kind,identifier = min(candidates)
        return kind,identifier

    def drag_marker_to(self, drag, x, y):
        position = self.map_position(x,y)
        position = (max(0,min(self.meta['w'],position[0]+drag['offset'][0])),
                    max(0,min(self.meta['h'],position[1]+drag['offset'][1])))
        kind,identifier = drag['marker']
        if kind == 'mortar':
            self.plan.mortar = position
        else:
            target = next((t for t in self.plan.targets if t['id']==identifier),None)
            if target is None:
                return
            target['position'] = position
            self.plan.active_id = identifier
        self.refresh_plan(persist=False)

    def motion(self, event):
        if self.drag is None or self.reference is None:
            return
        d = self.drag
        threshold = 1 if d['marker'] else 4
        if not d['moved']:
            if math.hypot(event.x-d['start'][0],event.y-d['start'][1]) < threshold:
                return
            d['moved'] = True
            if not d['marker']:
                try:
                    self.canvas.configure(cursor=self.grab_cursor)
                except tk.TclError:
                    self.grab_cursor = 'fleur'
                    self.canvas.configure(cursor=self.grab_cursor)
        if d['marker']:
            self.drag_marker_to(d,event.x,event.y)
        else:
            self.pan_scene(event.x-d['last'][0],event.y-d['last'][1])
        d['last'] = (event.x,event.y)

    def release(self, event):
        if self.drag is None:
            return
        d = self.end_drag()
        if self.reference is None or self.capture_pending:
            return
        if d['marker']:
            if d['moved']:
                self.drag_marker_to(d,event.x,event.y)
            self.save()
            return
        if d['moved']:
            self.pan_scene(event.x-d['last'][0],event.y-d['last'][1])
            self.cancel_pan_render()
            self.draw()
            return
        x,y = self.viewport.to_image(event.x,event.y)
        iw,ih = self.reference.size
        if 0 <= x < iw and 0 <= y < ih:
            position = (x/iw*self.meta['w'], y/ih*self.meta['h'])
            if d['pan']:
                self.popup_map_menu(event, position)
            else:
                hit = self.hit_target(event.x,event.y)
                if hit is not None:
                    self.select_target(hit)
                elif self.mode.get() == 'm':
                    self.set_mortar(position)
                else:
                    self.add_target(position)

    def hit_target(self, x, y):
        candidates = []
        radius = self.marker_hit_radius(19)
        for target in self.plan.targets:
            sx,sy = self.screen_position(target['position'])
            distance = math.hypot(x-sx,y-sy)
            if distance <= radius:
                candidates.append((distance,target['id']))
        return min(candidates)[1] if candidates else None

    def popup_map_menu(self, event, position):
        if hasattr(self, 'map_menu'):
            self.map_menu.destroy()
        menu = self.map_menu = tk.Menu(self.root, tearoff=False, font=('Microsoft YaHei UI',10),
                                      background=PANEL, foreground=TEXT, activebackground=ACTIVE,
                                      activeforeground=TEXT, borderwidth=1, relief='flat')
        marker = self.hit_marker(event.x, event.y)
        if marker is not None:
            kind, identifier = marker
            if kind == 'mortar':
                menu.add_command(label='将炮位转为目标', command=self.mortar_to_target)
            else:
                label = self.target_label(identifier)
                replace = '（清除原炮位）' if self.plan.mortar is not None else ''
                menu.add_command(label=f'将 {label} 设为炮位{replace}',
                                 command=lambda i=identifier: self.convert_target_to_mortar(i))
                menu.add_separator()
                menu.add_command(label=f'选中 {label}', command=lambda i=identifier: self.select_target(i))
                menu.add_command(label=f'删除 {label}', command=lambda i=identifier: self.delete_target(i))
        else:
            menu.add_command(label='设为炮位', command=lambda: self.set_mortar(position))
            menu.add_command(label='添加目标', command=lambda: self.add_target(position))
            if self.plan.active_id is not None:
                label = self.target_label(self.plan.active_id)
                menu.add_separator()
                menu.add_command(label=f'将 {label} 移到这里',
                                 command=lambda: self.move_active_target(position))
        try:
            menu.tk_popup(event.x_root,event.y_root)
        finally:
            menu.grab_release()

    def copy_result(self, identifier=None):
        identifier = self.plan.active_id if identifier is None else identifier
        active = self.solutions.get(identifier)
        if not active or 'error' in active or 'angle' not in active:
            self.status.set('当前目标暂无有效解算结果。')
            return False
        self.root.clipboard_clear()
        self.root.clipboard_append(f'{active["bearing"]:.1f}°  {active["angle"]}')
        self.status.set(f'{self.target_label(identifier)} 的方位和仰角已复制到剪贴板。')
        if getattr(self, 'target_results', None) is not None:
            self.target_results.show_copied(identifier)
        return True

    def save(self):
        if not self.map_selected and self.busy:
            self.generation += 1
            self.busy = False
        self.map_selected = True
        try:
            parts, params = parse_url(self.url)
            params.pop('m',None)
            params.pop('t',None)
            if self.plan.mortar:
                params['m'] = ','.join(f'{v:.1f}' for v in self.plan.mortar)
            if self.plan.targets:
                params['t'] = ';'.join(','.join(f'{v:.1f}' for v in t['position']) for t in self.plan.targets)
            self.url = urlunsplit((parts.scheme,parts.netloc,'','','/tools/mortar?'+urlencode(params)))
            data = {'version':3, 'url':self.url, 'plan_map':params['map'], 'plan':self.plan.export(),
                    'other_plans':self.other_plans}
            temporary = HOME/'settings.tmp.json'
            temporary.write_text(json.dumps(data,ensure_ascii=False),'utf-8')
            temporary.replace(HOME/'settings.json')
        except OSError as exc:
            self.status.set('设置保存失败：'+str(exc))

    def close(self):
        self.closed = True
        self.follower.stop()
        self.cancel_zoom_render()
        self.cancel_pan_render()
        self.hotkeys.stop()
        overlay = getattr(self, 'overlay', None)
        self.overlay = None
        if overlay is not None:
            overlay.destroy()
        self.root.destroy()


def main():
    if sys.platform == 'win32':
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError,OSError):
            ctypes.windll.user32.SetProcessDPIAware()
    root = tk.Tk()
    app = App(root)
    if '--smoke' in sys.argv:
        root.after(300,app.close)
    root.mainloop()
