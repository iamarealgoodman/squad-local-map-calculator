"""Compact, independently copyable target results alongside the map."""
import tkinter as tk
from tkinter import ttk

from theme import ACTIVE, ACCENT, BORDER, DANGER, FONT, MUTED, PANEL, TEXT


class TargetResultsPanel(ttk.Frame):
    def __init__(self, parent, select, copy, delete, overlay=None):
        super().__init__(parent, style='Panel.TFrame', padding=(9, 10), width=320)
        self.pack_propagate(False)
        self.select = select
        self.copy = copy
        self.overlay = overlay
        self.rows = {}
        self.targets = {}
        self.solutions = {}
        self.labels = {}
        self.overlay_active = False
        self.overlay_locked = False
        self.active_id = None
        self.hover_id = None
        self.hover_job = None
        self.tooltip = None
        self.copied_id = None
        self.copy_job = None
        self.columns = (68, 48, 58, 50, 52)

        heading = ttk.Frame(self, style='Panel.TFrame')
        heading.pack(fill='x', pady=(0, 8))
        ttk.Label(heading, text='目标结果', style='Panel.TLabel', font=(FONT, 12, 'bold')).pack(side='left')
        self.count = ttk.Label(heading, text='0 个目标', style='PanelMuted.TLabel')
        self.count.pack(side='right')
        self.mortar_status = ttk.Label(self, text='炮位未设置', style='PanelMuted.TLabel')
        self.mortar_status.pack(anchor='w', pady=(0, 10))

        list_frame = ttk.Frame(self, style='Panel.TFrame')
        list_frame.pack(fill='both', expand=True)
        self.canvas = tk.Canvas(list_frame, background=PANEL, highlightthickness=0, width=1)
        self.scrollbar = ttk.Scrollbar(list_frame, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.update_scrollbar)
        self.canvas.pack(side='left', fill='both', expand=True)
        self.body = tk.Frame(self.canvas, background=PANEL)
        self.body_window = self.canvas.create_window(0, 0, window=self.body, anchor='nw')
        self.canvas.bind('<Configure>', lambda event: self.canvas.itemconfigure(self.body_window, width=event.width))
        self.body.bind('<Configure>', lambda event: self.canvas.configure(scrollregion=self.canvas.bbox('all')))
        self.canvas.bind('<MouseWheel>', self.scroll)
        self.body.bind('<MouseWheel>', self.scroll)

        header = tk.Frame(self.body, background=PANEL)
        header.pack(fill='x', pady=(0, 4))
        self.header_labels = []
        for column, title in enumerate(('网格', '方位', '仰角', '距离', '')):
            header.grid_columnconfigure(column, minsize=self.columns[column], weight=int(column == 2))
            label = tk.Label(header, text=title, background=PANEL, foreground=MUTED, font=(FONT, 9), anchor='center')
            label.grid(row=0, column=column, sticky='ew', pady=3)
            self.header_labels.append(label)
        self.row_container = tk.Frame(self.body, background=PANEL)
        self.row_container.pack(fill='x')
        self.empty = ttk.Label(self.row_container, text='右键地图设置炮位和目标',
                               style='PanelMuted.TLabel', wraplength=250, justify='center')
        self.empty.pack(fill='x', pady=18)
        footer = ttk.Frame(self, style='Panel.TFrame')
        footer.pack(fill='x', pady=(10, 0))
        self.feedback = ttk.Label(footer, text='悬浮目标查看详情', style='PanelMuted.TLabel')
        self.feedback.pack(anchor='w', pady=(0, 6))
        actions = ttk.Frame(footer, style='Panel.TFrame')
        actions.pack(fill='x')
        self.overlay_button = ttk.Button(actions, text='置顶显示', command=overlay,
                                         state='normal' if overlay is not None else 'disabled')
        self.overlay_button.pack(side='left')
        self.delete_button = ttk.Button(actions, text='删除选中目标', command=delete,
                                        style='Danger.TButton', state='disabled')
        self.delete_button.pack(side='right')

    def set_overlay_state(self, active):
        self.overlay_active = bool(active)
        if not self.overlay_active:
            self.overlay_locked = False
        self.refresh_overlay_button()

    def set_overlay_locked(self, locked):
        self.overlay_locked = bool(locked and self.overlay_active)
        self.refresh_overlay_button()

    def refresh_overlay_button(self):
        if not self.overlay_active:
            text = '置顶显示'
        elif self.overlay_locked:
            text = '解锁悬浮窗'
        else:
            text = '关闭置顶显示'
        self.overlay_button.configure(
            text=text, style='Primary.TButton' if self.overlay_active else 'TButton')

    def scroll(self, event):
        self.canvas.yview_scroll(-1 if event.delta > 0 else 1, 'units')
        self.hide_tooltip()
        return 'break'

    def update_scrollbar(self, first, last):
        self.scrollbar.set(first, last)
        overflow = float(first) > 0 or float(last) < 1
        if overflow and not self.scrollbar.winfo_manager():
            self.scrollbar.pack(side='right', fill='y', before=self.canvas)
        elif not overflow and self.scrollbar.winfo_manager():
            self.scrollbar.pack_forget()

    def create_row(self, identifier):
        frame = tk.Frame(self.row_container, background=PANEL, highlightthickness=1,
                         highlightbackground=BORDER)
        frame.pack(fill='x', pady=(0, 4))
        labels = []
        for column in range(4):
            frame.grid_columnconfigure(column, minsize=self.columns[column], weight=int(column == 2))
            label = tk.Label(frame, background=PANEL, foreground=TEXT,
                             font=(FONT, 10, 'bold') if column in (0, 1, 2) else (FONT, 9),
                             anchor='center', padx=0)
            label.grid(row=0, column=column, sticky='ew', pady=7)
            labels.append(label)
        frame.grid_columnconfigure(4, minsize=self.columns[4])
        button = ttk.Button(frame, text='复制', style='ResultCopy.TButton',
                            command=lambda: self.copy(identifier))
        button.grid(row=0, column=4, sticky='ew', padx=(1, 3), pady=4)
        for widget in (frame, *labels, button):
            widget.bind('<Enter>', lambda event, i=identifier: self.schedule_tooltip(i))
            widget.bind('<Leave>', lambda event, i=identifier: self.after(60, self.check_hover, i))
            widget.bind('<MouseWheel>', self.scroll)
        for widget in (frame, *labels):
            widget.bind('<Button-1>', lambda event, i=identifier: self.select(i))
            widget.configure(cursor='hand2')
        self.rows[identifier] = (frame, labels, button)

    def update_results(self, plan, solutions, unit, terrain_range, labels=None):
        self.targets = {target['id']: target for target in plan.targets}
        self.solutions = solutions
        self.labels = dict(labels or {})
        self.active_id = plan.active_id
        self.count.configure(text=f'{len(self.targets)} 个目标')
        self.header_labels[2].configure(text='密位' if unit == 'mil' else '仰角')
        if plan.mortar:
            description = '炮位已设置'
            if terrain_range is not None:
                description += f'  ·  最远 {terrain_range[1]:.0f}m'
        else:
            description = '炮位未设置'
        self.mortar_status.configure(text=description)
        self.delete_button.configure(state='normal' if self.active_id is not None else 'disabled')
        for identifier in list(self.rows):
            if identifier not in self.targets:
                if self.hover_id == identifier:
                    self.hide_tooltip()
                self.rows.pop(identifier)[0].destroy()
        if not self.targets:
            self.empty.configure(text='右键地图添加目标' if plan.mortar else '右键地图设置炮位和目标')
            self.empty.pack(fill='x', pady=18)
            return
        self.empty.pack_forget()
        for identifier in self.targets:
            if identifier not in self.rows:
                self.create_row(identifier)
            frame, labels, button = self.rows[identifier]
            solution = solutions.get(identifier) or {}
            valid = 'angle' in solution and 'error' not in solution
            text = (self.labels.get(identifier, '—'),
                    f'{solution["bearing"]:.1f}°' if 'bearing' in solution else '—',
                    solution['angle'].replace(' 密位', '') if valid else '—',
                    f'{solution["distance"]:.0f}m' if 'distance' in solution else '—')
            selected = plan.active_id == identifier
            background = ACTIVE if selected else PANEL
            frame.configure(background=background, highlightbackground=ACCENT if selected else BORDER)
            for column, label in enumerate(labels):
                label.configure(text=text[column], background=background,
                                foreground=DANGER if column == 2 and 'error' in solution else TEXT)
            button.configure(state='normal' if valid else 'disabled',
                             text='已复制' if self.copied_id == identifier else '复制')
        if list(self.rows) != list(self.targets):
            self.rows = {identifier: self.rows[identifier] for identifier in self.targets}
            for frame, _, _ in self.rows.values():
                frame.pack_forget()
                frame.pack(fill='x', pady=(0, 4))

    def show_copied(self, identifier):
        if self.copy_job is not None:
            self.after_cancel(self.copy_job)
        self.clear_copied()
        self.copied_id = identifier
        self.feedback.configure(text=f'{self.labels.get(identifier, "—")} 已复制到剪贴板',
                                foreground=ACCENT)
        if identifier in self.rows:
            self.rows[identifier][2].configure(text='已复制')
        self.copy_job = self.after(2200, self.clear_copied)

    def clear_copied(self):
        if self.copied_id in self.rows:
            self.rows[self.copied_id][2].configure(text='复制')
        self.copied_id = None
        self.copy_job = None
        self.feedback.configure(text='悬浮目标查看详情', foreground=MUTED)

    def schedule_tooltip(self, identifier):
        if self.hover_id == identifier:
            return
        self.hide_tooltip()
        self.hover_id = identifier
        self.hover_job = self.after(450, self.show_tooltip, identifier)

    def check_hover(self, identifier):
        if self.hover_id != identifier or identifier not in self.rows:
            return
        row = self.rows[identifier][0]
        x, y = self.winfo_pointerxy()
        if not (row.winfo_rootx() <= x < row.winfo_rootx()+row.winfo_width()
                and row.winfo_rooty() <= y < row.winfo_rooty()+row.winfo_height()):
            self.hide_tooltip()

    def hide_tooltip(self):
        if self.hover_job is not None:
            self.after_cancel(self.hover_job)
            self.hover_job = None
        if self.tooltip is not None:
            self.tooltip.destroy()
            self.tooltip = None
        self.hover_id = None

    def show_tooltip(self, identifier):
        self.hover_job = None
        if self.hover_id != identifier or identifier not in self.targets:
            return
        target = self.targets[identifier]
        solution = self.solutions.get(identifier) or {}
        position = target['position']
        lines = [f'坐标  {position[0]:.1f}, {position[1]:.1f}']
        if not solution:
            lines.append('请先设置炮位')
        elif 'error' in solution:
            lines.append(solution['error'])
        elif 'angle' in solution:
            lines.extend((f'精确距离  {solution["distance"]:.1f} 米',
                          f'高差  {solution["dz"]:+.1f} 米',
                          f'飞行时间  {solution["tof"]:.1f} 秒'))
            if 'spread_h' in solution:
                lines.append(f'散布  左右 ±{solution["spread_h"]:.0f}m / 前后 ±{solution["spread_v"]:.0f}m')
        tooltip = self.tooltip = tk.Toplevel(self)
        tooltip.withdraw()
        tooltip.overrideredirect(True)
        tooltip.transient(self.winfo_toplevel())
        frame = tk.Frame(tooltip, background=PANEL, highlightthickness=1, highlightbackground=BORDER,
                         padx=12, pady=9)
        frame.pack(fill='both', expand=True)
        tk.Label(frame, text=f'{self.labels.get(identifier, "—")}  详细解算',
                 background=PANEL, foreground=ACCENT,
                 font=(FONT, 10, 'bold'), anchor='w').pack(fill='x', pady=(0, 5))
        tk.Label(frame, text='\n'.join(lines), background=PANEL, foreground=TEXT,
                 font=(FONT, 9), justify='left', anchor='w').pack(fill='x')
        tooltip.update_idletasks()
        row = self.rows[identifier][0]
        x = max(0, row.winfo_rootx() - tooltip.winfo_reqwidth() - 8)
        y = min(row.winfo_rooty(), self.winfo_screenheight()-tooltip.winfo_reqheight()-8)
        tooltip.geometry(f'+{x}+{max(0,y)}')
        tooltip.deiconify()
