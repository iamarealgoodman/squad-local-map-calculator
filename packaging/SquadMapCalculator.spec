# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files

root = Path(SPECPATH).resolve().parent

hidden_imports = [
    'winrt.runtime',
    'winrt.system',
    'winrt.windows.foundation',
    'winrt.windows.foundation.collections',
    'winrt.windows.globalization',
    'winrt.windows.graphics.imaging',
    'winrt.windows.media.ocr',
    'winrt.windows.storage.streams',
    'onnxruntime',
    'rapidocr.main',
    'rapidocr.cal_rec_boxes.main',
    'rapidocr.ch_ppocr_cls.main',
    'rapidocr.ch_ppocr_det.main',
    'rapidocr.ch_ppocr_rec.main',
    'rapidocr.inference_engine.onnxruntime.main',
]

a = Analysis(
    [str(root / 'app.py')],
    pathex=[str(root)],
    binaries=[],
    datas=[(str(root / 'grid_calibration.json'), '.')] + collect_data_files('rapidocr'),
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'matplotlib', 'scipy', 'pandas', 'torch', 'IPython', 'ipykernel',
        'ipywidgets', 'jupyter', 'notebook', 'PyQt5', 'PyQt6', 'PySide2',
        'PySide6', 'pytest', 'paramiko', 'zmq', 'nacl', 'bcrypt',
        'tqdm.notebook', 'tqdm.gui',
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='SquadMapCalculator',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(root / 'packaging' / 'app.ico'),
    version=str(root / 'packaging' / 'version_info.txt'),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='SquadMapCalculator',
)
