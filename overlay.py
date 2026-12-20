"""Always-on-top target readout designed to stay visible over the game."""
import ctypes
import sys
import tkinter as tk

from theme import FONT

OVERLAY_BG = '#14201a'
OVERLAY_PANEL = '#1b2a22'
OVERLAY_ACTIVE = '#294536'
OVERLAY_BORDER = '#527b68'
OVERLAY_TEXT = '#f3f7f2'
OVERLAY_MUTED = '#a6b8ad'
OVERLAY_ACCENT = '#8fe0bf'
OVERLAY_ERROR = '#ff9b9f'

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020


def format_rows(targets, solutions, unit, labels=None):
    """Return the unit heading, display rows and any target errors."""
    heading = '密位' if unit == 'mil' else '仰角'
    rows, errors = [], []
    labels = dict(labels or {})
    for target in targets:
        identifier = target['id']
        label = labels.get(identifier, '—')
        solution = solutions.get(identifier) or {}
        valid = 'angle' in solution and 'error' not in solution
        rows.append((
            label,
            f'{solution["bearing"]:.1f}°' if 'bearing' in solution else '—',
            solution['angle'].replace(' 密位', '') if valid else '—',
            f'{solution["distance"]:.0f}m' if 'distance' in solution else '—',
        ))
        if 'error' in solution:
            errors.append(f'{label} {solution["error"]}')
    return heading, rows, errors


class TargetOverlay:
    def __init__(self, root, on_close, on_move=None, position=None, on_lock=None,
                 locked=False):
        self.root = root
        self.on_close = on_close
        self.on_move = on_move
        self.on_lock = on_lock
        self.drag = None
        self.suspended = False
        self.locked = bool(locked)
        self.rows = {}
        self.columns = (78, 82, 88, 68)

        window = self.window = tk.Toplevel(root)
        window.withdraw()
        window.title('目标解算 · 置顶显示')
        window.overrideredirect(True)
        self._topmost()
        try:
            window.attributes('-toolwindow', True)
        except tk.TclError:
            pass
        try:
            window.attributes('-alpha', 0.92)
        except tk.TclError:
            pass
        window.configure(background=OVERLAY_BORDER)

        self.frame = tk.Frame(window, background=OVERLAY_BG, padx=12, pady=9)
        self.frame.pack(fill='both', expand=True, padx=1, pady=1)
        header = self.header = tk.Frame(self.frame, background=OVERLAY_BG)
        header.pack(fill='x', pady=(0, 6))
        title = tk.Label(header, text='目标解算', background=OVERLAY_BG, foreground=OVERLAY_ACCENT,
                         font=(FONT, 10, 'bold'))
        title.pack(side='left')
        self.hint = tk.Label(header, text='置顶 · 按住拖动', background=OVERLAY_BG,
                             foreground=OVERLAY_MUTED, font=(FONT, 8))
        self.hint.pack(side='left', padx=(8, 0))
        close = self.close_button = tk.Label(header, text='×', background=OVERLAY_BG,
                                             foreground=OVERLAY_MUTED, font=(FONT, 12, 'bold'),
                                             cursor='hand2', padx=4)
        close.pack(side='right')
        lock = self.lock_button = tk.Label(header, text='锁定', background=OVERLAY_BG,
                                           foreground=OVERLAY_MUTED, font=(FONT, 8, 'bold'),
                                           cursor='hand2', padx=5)
        lock.pack(side='right')
        close.bind('<Button-1>', lambda event: self.on_close())
        close.bind('<Enter>', lambda event: close.configure(foreground=OVERLAY_ERROR))
        close.bind('<Leave>', lambda event: close.configure(foreground=OVERLAY_MUTED))
        lock.bind('<Button-1>', self._lock_clicked)
        lock.bind('<Enter>', lambda event: None if self.locked else lock.configure(
            foreground=OVERLAY_ACCENT))
        lock.bind('<Leave>', lambda event: lock.configure(
            foreground=OVERLAY_ACCENT if self.locked else OVERLAY_MUTED))
        for widget in (header, title, self.hint):
            self._bind_drag(widget)

        table_header = tk.Frame(self.frame, background=OVERLAY_BG)
        table_header.pack(fill='x', pady=(0, 3))
        self.header_labels = []
        for column, text in enumerate(('网格', '方位', '仰角', '距离')):
            table_header.grid_columnconfigure(column, minsize=self.columns[column],
                                              weight=int(column == 2))
            label = tk.Label(table_header, text=text, background=OVERLAY_BG,
                             foreground=OVERLAY_MUTED, font=(FONT, 8), anchor='center')
            label.grid(row=0, column=column, sticky='ew')
            self.header_labels.append(label)
            self._bind_drag(label)

        self.row_container = tk.Frame(self.frame, background=OVERLAY_BG)
        self.row_container.pack(fill='x')
        self.empty = tk.Label(self.row_container, text='暂无目标', background=OVERLAY_BG,
                              foreground=OVERLAY_MUTED, font=(FONT, 9), anchor='center')
        self.empty.pack(fill='x', pady=(8, 4))
        self._bind_drag(self.empty)
        self.note = tk.Label(self.frame, text='', background=OVERLAY_BG, foreground=OVERLAY_ERROR,
                             font=(FONT, 8), justify='left', anchor='w', wraplength=300)
        self._bind_drag(self.note)

        window.update_idletasks()
        self.x, self.y = self._clamp_position(position)
        window.geometry(f'+{self.x}+{self.y}')
        window.deiconify()
        self._enforce_topmost()
        self.set_locked(self.locked)

    def _lock_clicked(self, event=None):
        """Latch the overlay; only the main application can clear this state."""
        if self.locked:
            return 'break'
        self.set_locked(True)
        if self.on_lock is not None:
            self.on_lock(True)
        return 'break'

    def set_locked(self, locked):
        """Enable or disable native mouse pass-through for the overlay."""
        self.locked = bool(locked)
        if self.locked:
            self.drag = None
        try:
            self.lock_button.configure(
                text='已锁' if self.locked else '锁定',
                foreground=OVERLAY_ACCENT if self.locked else OVERLAY_MUTED,
                cursor='arrow' if self.locked else 'hand2')
            self.hint.configure(text='已锁定 · 到计算器解锁' if self.locked
                                else '置顶 · 按住拖动')
        except (AttributeError, tk.TclError):
            pass
        self._apply_click_through()

    def _topmost(self):
        try:
            self.window.attributes('-topmost', True)
        except tk.TclError:
            pass

    def _window_handle(self):
        user32 = ctypes.windll.user32
        user32.GetParent.restype = ctypes.c_void_p
        user32.GetParent.argtypes = [ctypes.c_void_p]
        return int(user32.GetParent(self.window.winfo_id()) or self.window.winfo_id())

    @staticmethod
    def _long_functions():
        user32 = ctypes.windll.user32
        getter = getattr(user32, 'GetWindowLongPtrW', user32.GetWindowLongW)
        setter = getattr(user32, 'SetWindowLongPtrW', user32.SetWindowLongW)
        getter.argtypes = [ctypes.c_void_p, ctypes.c_int]
        getter.restype = ctypes.c_ssize_t
        setter.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
        setter.restype = ctypes.c_ssize_t
        return user32, getter, setter

    def _extended_style(self):
        if sys.platform != 'win32':
            return 0
        _, getter, _ = self._long_functions()
        return int(getter(ctypes.c_void_p(self._window_handle()), GWL_EXSTYLE))

    def _apply_click_through(self):
        """Remove the window from normal mouse hit-testing while locked."""
        if sys.platform != 'win32':
            return
        try:
            self.window.update_idletasks()
            user32, getter, setter = self._long_functions()
            hwnd = ctypes.c_void_p(self._window_handle())
            style = int(getter(hwnd, GWL_EXSTYLE))
            updated = style | WS_EX_LAYERED
            if self.locked:
                updated |= WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
            else:
                updated &= ~(WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)
            if updated != style:
                setter(hwnd, GWL_EXSTYLE, updated)
            user32.SetWindowPos.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, ctypes.c_int, ctypes.c_uint,
            ]
            user32.SetWindowPos.restype = ctypes.c_int
            user32.SetWindowPos(hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0,
                                SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
                                | SWP_FRAMECHANGED)
        except (AttributeError, OSError, tk.TclError, ValueError):
            pass

    def _enforce_topmost(self):
        self._topmost()
        if not self.locked:
            try:
                self.window.lift()
            except tk.TclError:
                pass
        if sys.platform != 'win32':
            return
        try:
            self.window.update_idletasks()
            user32 = ctypes.windll.user32
            hwnd = self._window_handle()
            user32.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(-1),
                                0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
        except (AttributeError, OSError, tk.TclError):
            pass
        self._apply_click_through()

    def _clamp_position(self, position):
        screen_w = self.window.winfo_screenwidth()
        screen_h = self.window.winfo_screenheight()
        width = max(1, self.window.winfo_reqwidth())
        height = max(1, self.window.winfo_reqheight())
        if not position or position[0] is None or position[1] is None:
            return max(0, screen_w - width - 28), 28
        x, y = int(position[0]), int(position[1])
        x = min(max(0, x), max(0, screen_w - width))
        y = min(max(0, y), max(0, screen_h - height))
        return x, y

    def _bind_drag(self, widget):
        widget.bind('<ButtonPress-1>', self.press)
        widget.bind('<B1-Motion>', self.motion)
        widget.bind('<ButtonRelease-1>', self.release)

    def press(self, event):
        self.drag = (event.x_root - self.window.winfo_x(),
                     event.y_root - self.window.winfo_y())

    def motion(self, event):
        if self.drag is None:
            return
        offset_x, offset_y = self.drag
        width = max(1, self.window.winfo_width())
        height = max(1, self.window.winfo_height())
        screen_w = self.window.winfo_screenwidth()
        screen_h = self.window.winfo_screenheight()
        self.x = min(max(0, event.x_root - offset_x), max(0, screen_w - width))
        self.y = min(max(0, event.y_root - offset_y), max(0, screen_h - height))
        self.window.geometry(f'+{self.x}+{self.y}')

    def release(self, event):
        if self.drag is not None and self.on_move is not None:
            self.on_move(self.x, self.y)
        self.drag = None

    def create_row(self, identifier):
        frame = tk.Frame(self.row_container, background=OVERLAY_PANEL, highlightthickness=1,
                         highlightbackground=OVERLAY_PANEL, padx=2, pady=3)
        frame.pack(fill='x', pady=(0, 3))
        labels = []
        for column in range(4):
            frame.grid_columnconfigure(column, minsize=self.columns[column],
                                       weight=int(column == 2))
            font = (FONT, 14, 'bold') if column in (1, 2) else (FONT, 11, 'bold')
            label = tk.Label(frame, background=OVERLAY_PANEL, foreground=OVERLAY_TEXT,
                             font=font, anchor='center')
            label.grid(row=0, column=column, sticky='ew', pady=2)
            labels.append(label)
            self._bind_drag(label)
        self._bind_drag(frame)
        self.rows[identifier] = (frame, labels)

    def update_results(self, plan, solutions, unit, labels=None):
        heading, rows, errors = format_rows(plan.targets, solutions, unit, labels)
        self.header_labels[2].configure(text=heading)
        targets = [target['id'] for target in plan.targets]
        for identifier in list(self.rows):
            if identifier not in targets:
                self.rows.pop(identifier)[0].destroy()
        if not targets:
            self.empty.configure(text='右键地图设置炮位和目标' if not plan.mortar else '右键地图添加目标')
            self.empty.pack(fill='x', pady=(8, 4))
        else:
            self.empty.pack_forget()
            for identifier, values in zip(targets, rows):
                if identifier not in self.rows:
                    self.create_row(identifier)
                frame, labels = self.rows[identifier]
                solution = solutions.get(identifier) or {}
                selected = plan.active_id == identifier
                background = OVERLAY_ACTIVE if selected else OVERLAY_PANEL
                frame.configure(background=background,
                                highlightbackground=OVERLAY_ACCENT if selected else OVERLAY_PANEL)
                for column, label in enumerate(labels):
                    if column == 0:
                        foreground = OVERLAY_ACCENT
                    elif column == 3:
                        foreground = OVERLAY_MUTED
                    elif column == 2 and 'error' in solution:
                        foreground = OVERLAY_ERROR
                    else:
                        foreground = OVERLAY_TEXT
                    label.configure(text=values[column], background=background, foreground=foreground)
            if list(self.rows) != targets:
                self.rows = {identifier: self.rows[identifier] for identifier in targets}
                for frame, _ in self.rows.values():
                    frame.pack_forget()
                    frame.pack(fill='x', pady=(0, 3))
        if errors:
            self.note.configure(text=' · '.join(errors[:2]))
            if not self.note.winfo_manager():
                self.note.pack(fill='x', pady=(4, 0))
        else:
            self.note.pack_forget()
        self.window.update_idletasks()

    def suspend(self):
        if not self.suspended:
            self.suspended = True
            self.window.withdraw()

    def resume(self):
        if self.suspended:
            self.suspended = False
            self.window.deiconify()
            self._enforce_topmost()

    def destroy(self):
        try:
            self.window.destroy()
        except tk.TclError:
            pass
