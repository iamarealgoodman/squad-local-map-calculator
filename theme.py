"""The desktop map workspace's visual theme."""
import ctypes
import sys
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk


BG = '#eeeee6'
PANEL = '#f7f8f1'
FIELD = '#e5e9df'
BORDER = '#cdd6ca'
TEXT = '#26352e'
MUTED = '#64746a'
ACCENT = '#387a5f'
ACTIVE = '#d2e5d8'
FOLLOW = '#e0ecdf'
DANGER = '#a05256'
MAP_BG = '#e1e5da'
FONT = 'Microsoft YaHei UI'


def configure_titlebar(window):
    if sys.platform != 'win32':
        return
    try:
        window.update_idletasks()
        user32 = ctypes.windll.user32
        user32.GetParent.restype = ctypes.c_void_p
        user32.GetParent.argtypes = [ctypes.c_void_p]
        handle = user32.GetParent(window.winfo_id()) or window.winfo_id()
        dwm = ctypes.windll.dwmapi.DwmSetWindowAttribute
        for attribute, value in ((20, 0), (35, int.from_bytes(bytes.fromhex(BG[1:]), 'little')),
                                 (36, int.from_bytes(bytes.fromhex(TEXT[1:]), 'little'))):
            setting = ctypes.c_int(value)
            dwm(ctypes.c_void_p(handle), attribute, ctypes.byref(setting), ctypes.sizeof(setting))
    except (AttributeError, OSError):
        pass


def rounded_image(root, fill, outline, size=20, radius=5):
    image = Image.new('RGBA', (size*3, size*3))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((1, 1, size*3-2, size*3-2), radius=radius*3,
                           fill=fill, outline=outline, width=3)
    return ImageTk.PhotoImage(image.resize((size, size), Image.Resampling.LANCZOS), master=root)


def checkbox_image(root, selected, disabled=False):
    size = 16
    image = Image.new('RGBA', (size*3, size*3))
    draw = ImageDraw.Draw(image)
    line = '#bcc8bc' if disabled else '#aab8ac'
    fill = ACTIVE if selected else FIELD
    if selected and not disabled:
        line = '#91b7a4'
        fill = '#b8d6c5'
    draw.rounded_rectangle((3, 3, 44, 44), radius=10, fill=fill, outline=line, width=3)
    if selected:
        draw.line([(12, 24), (20, 32), (36, 15)], fill=ACCENT if not disabled else MUTED, width=5, joint='curve')
    return ImageTk.PhotoImage(image.resize((size, size), Image.Resampling.LANCZOS), master=root)


def configure_theme(root):
    style = ttk.Style(root)
    style.theme_use('clam')
    root.configure(background=BG)
    root.option_add('*TCombobox*Listbox.background', FIELD)
    root.option_add('*TCombobox*Listbox.foreground', TEXT)
    root.option_add('*TCombobox*Listbox.selectBackground', ACTIVE)
    root.option_add('*TCombobox*Listbox.selectForeground', TEXT)
    root.option_add('*TCombobox*Listbox.font', (FONT, 10))
    style.configure('.', font=(FONT, 10), background=BG, foreground=TEXT,
                    bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
                    focuscolor=ACCENT, troughcolor=BG)
    style.configure('TFrame', background=BG)
    style.configure('Panel.TFrame', background=PANEL)
    style.configure('TLabel', background=BG, foreground=TEXT)
    style.configure('Muted.TLabel', foreground=MUTED, font=(FONT, 9))
    style.configure('Title.TLabel', font=(FONT, 17, 'bold'), foreground=TEXT)
    style.configure('Panel.TLabel', background=PANEL, foreground=TEXT)
    style.configure('PanelMuted.TLabel', background=PANEL, foreground=MUTED, font=(FONT, 9))
    style.configure('PanelHeading.TLabel', background=PANEL, foreground=MUTED, font=(FONT, 9, 'bold'))
    style.configure('Result.TLabel', background=PANEL, font=(FONT, 13, 'bold'), foreground=ACCENT)
    style.configure('Follow.TFrame', background=FOLLOW)
    style.configure('FollowTitle.TLabel', background=FOLLOW, foreground=ACCENT, font=(FONT, 10, 'bold'))
    style.configure('FollowText.TLabel', background=FOLLOW, foreground=TEXT, font=(FONT, 9))

    images = []

    def background_element(name, normal, hover, pressed, selected=None):
        palette = [normal, hover, pressed, (PANEL, BORDER), (normal[0], ACCENT)]
        if selected:
            palette.append(selected)
        photos = [rounded_image(root, *pair) for pair in palette]
        images.extend(photos)
        states = [('disabled', photos[3]), ('pressed', photos[2])]
        if selected:
            states.append(('selected', photos[5]))
        states.extend([('active', photos[1]), ('focus', photos[4])])
        element = f'SC.{name}.background'
        style.element_create(element, 'image', photos[0], *states, border=6, sticky='nswe')
        return element

    def button(name, normal, hover, pressed, foreground=TEXT, padding=(9, 3), font=(FONT, 10)):
        element = background_element(name, normal, hover, pressed)
        style.layout(name, [(element, {'sticky': 'nswe', 'children': [
            ('Button.padding', {'sticky': 'nswe', 'children': [('Button.label', {'sticky': 'nswe'})]})]})])
        style.configure(name, foreground=foreground, padding=padding, font=font, anchor='center', width=0)
        style.map(name, foreground=[('disabled', '#96a398'), ('!disabled', foreground)],
                  background=[('disabled', PANEL), ('pressed', PANEL), ('active', PANEL)])

    neutral = (FIELD, BORDER)
    neutral_hover = ('#dbe3d7', '#b7c5b8')
    neutral_press = ('#cdded0', '#9eb4a5')
    button('TButton', neutral, neutral_hover, neutral_press)
    button('Primary.TButton', ('#bfdaca', '#a6c8b4'), ('#adcdb9', '#97bca6'), ('#9bc0a8', '#86b19a'), TEXT)
    button('Quiet.TButton', (BG, BG), neutral_hover, neutral_press, MUTED)
    button('Danger.TButton', ('#f0e5e1', '#dfcdc8'), ('#ebd9d6', '#d9b6b2'),
           ('#e5cdca', '#c89d9b'), DANGER)
    button('FollowActive.TButton', (FOLLOW, '#aac7b1'), ('#d0e6d7', '#91b6a0'), neutral_press, ACCENT)
    button('MapNav.TButton', neutral, neutral_hover, neutral_press, padding=(6, 2), font=(FONT, 9))
    button('MapZoom.TButton', neutral, neutral_hover, neutral_press, padding=(4, 3), font=(FONT, 13, 'bold'))
    button('ResultCopy.TButton', neutral, neutral_hover, neutral_press, padding=(3, 2), font=(FONT, 9))

    mode_element = background_element('mode', (PANEL, BORDER), neutral_hover, neutral_press,
                                      selected=(ACTIVE, '#9dbfa9'))
    style.layout('Mode.TRadiobutton', [(mode_element, {'sticky': 'nswe', 'children': [
        ('Radiobutton.padding', {'sticky': 'nswe', 'children': [('Radiobutton.label', {'sticky': 'nswe'})]})]})])
    style.configure('Mode.TRadiobutton', font=(FONT, 9), padding=(9, 3), background=PANEL, foreground=MUTED)
    style.map('Mode.TRadiobutton', foreground=[('selected', ACCENT), ('active', TEXT)])

    unchecked, checked, disabled, checked_disabled = (
        checkbox_image(root, False), checkbox_image(root, True),
        checkbox_image(root, False, True), checkbox_image(root, True, True))
    images.extend((unchecked, checked, disabled, checked_disabled))
    style.element_create('SC.Check.indicator', 'image', unchecked,
                         ('disabled', 'selected', checked_disabled), ('disabled', disabled), ('selected', checked))
    style.layout('TCheckbutton', [('Checkbutton.padding', {'sticky': 'nswe', 'children': [
        ('SC.Check.indicator', {'side': 'left', 'sticky': ''}),
        ('Checkbutton.focus', {'side': 'left', 'sticky': 'w', 'children': [('Checkbutton.label', {'sticky': 'nswe'})]})]})])
    style.configure('TCheckbutton', background=BG, foreground=MUTED, padding=(2, 3), font=(FONT, 9))
    style.configure('Panel.TCheckbutton', background=PANEL)
    style.map('TCheckbutton', foreground=[('selected', TEXT), ('active', TEXT), ('disabled', '#66766d')],
              background=[('active', BG)])
    style.map('Panel.TCheckbutton', background=[('active', PANEL)])

    for name in ('TCombobox', 'TEntry'):
        style.configure(name, background=FIELD, fieldbackground=FIELD, foreground=TEXT,
                        insertcolor=TEXT, arrowcolor=MUTED, selectbackground=ACTIVE, selectforeground=TEXT,
                        padding=(8, 5), relief='flat', borderwidth=1)
        style.map(name, fieldbackground=[('readonly', FIELD), ('disabled', PANEL)],
                  foreground=[('disabled', MUTED)], bordercolor=[('focus', ACCENT)])
    style.configure('Treeview', background=PANEL, fieldbackground=PANEL, foreground=TEXT,
                    rowheight=30, borderwidth=0)
    style.map('Treeview', background=[('selected', ACTIVE)], foreground=[('selected', TEXT)])
    style.configure('Treeview.Heading', background=FIELD, foreground=MUTED, padding=(8, 8), relief='flat',
                    font=(FONT, 9, 'bold'))
    style.map('Treeview.Heading', background=[('active', '#d9e3d7')])
    style.configure('TNotebook', background=BG, borderwidth=0, tabmargins=(0, 0, 0, 0))
    style.configure('TNotebook.Tab', background=FIELD, foreground=MUTED, padding=(12, 8), borderwidth=0)
    style.map('TNotebook.Tab', background=[('selected', PANEL), ('active', '#d9e3d7')],
              foreground=[('selected', ACCENT), ('active', TEXT)])
    style.configure('TSeparator', background=BORDER)
    for name in ('TScrollbar', 'Vertical.TScrollbar', 'Horizontal.TScrollbar'):
        style.configure(name, background=BORDER, troughcolor=PANEL, arrowcolor=MUTED,
                        lightcolor=BORDER, darkcolor=BORDER, bordercolor=PANEL, borderwidth=0)
        style.map(name, background=[('pressed', '#9eb9a9'), ('active', '#b7c9ba'), ('!active', BORDER)],
                  arrowcolor=[('disabled', BORDER), ('!disabled', MUTED)])
    icon = Image.new('RGBA', (64, 64))
    draw = ImageDraw.Draw(icon)
    draw.rounded_rectangle((2, 2, 61, 61), radius=14, fill=PANEL, outline=BORDER, width=2)
    draw.ellipse((15, 15, 49, 49), outline=ACCENT, width=3)
    for start, end in [((32, 8), (32, 20)), ((32, 44), (32, 56)),
                       ((8, 32), (20, 32)), ((44, 32), (56, 32))]:
        draw.line((start, end), fill=ACCENT, width=3)
    draw.ellipse((28, 28, 36, 36), fill=ACCENT)
    root._app_icon = ImageTk.PhotoImage(icon, master=root)
    root.iconphoto(True, root._app_icon)
    root._theme_images = images
    configure_titlebar(root)
