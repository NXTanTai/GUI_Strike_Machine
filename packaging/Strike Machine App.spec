# -*- mode: python ; coding: utf-8 -*-
# Build (từ thư mục gốc repo): pyinstaller "packaging/Strike Machine App.spec"
# Đường dẫn nguồn tính từ gốc repo (ROOT), không phụ thuộc thư mục chạy lệnh.
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))  # noqa: F821 (SPECPATH do PyInstaller cấp)


a = Analysis(
    [os.path.join(ROOT, 'main.py')],
    pathex=[ROOT],
    binaries=[(os.path.join(ROOT, 'packaging', 'lib', 'snap7.dll'), '.')],
    datas=[(os.path.join(ROOT, 'assets', 'gifs'), os.path.join('assets', 'gifs')),
           (os.path.join(ROOT, 'translations', 'tech_link_theme_vn.qm'), 'translations'),
           (os.path.join(ROOT, 'translations', 'tech_link_theme_cn.qm'), 'translations'),
           (os.path.join(ROOT, 'translations', 'tech_link_theme_en.qm'), 'translations')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Qt module app không dùng (WebEngine = Chromium ~205 MB)
        "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
        "PySide6.QtWebChannel", "PySide6.QtWebSockets",
        "PySide6.QtQuick", "PySide6.QtQuick3D", "PySide6.QtQuickWidgets", "PySide6.QtQml",
        "PySide6.QtPdf", "PySide6.QtPdfWidgets",   # QtDesigner: Custom_Widgets cần, KHÔNG loại
        "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.Qt3DExtras",
        "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
        "PySide6.QtBluetooth", "PySide6.QtPositioning",   # QtDataVisualization: Custom_Widgets nạp, KHÔNG loại
        "PySide6.QtLocation", "PySide6.QtSensors", "PySide6.QtTextToSpeech",
        # Thư viện bị kéo vào gián tiếp, app không cần
        # setuptools: Custom_Widgets.iconify cần distutils (do setuptools cung cấp), KHÔNG loại
        "scipy", "tkinter", "IPython", "jupyter", "notebook", "pytest",
    ],
    noarchive=False,
    optimize=0,
)

# Bỏ DLL Qt lớn không dùng (phòng khi hook PySide6 vẫn chép vào)
_DROP_BIN = ("qt6webengine", "qt6quick", "qt6qml", "qt6pdf", "qt63d",
             "qt6multimedia", "opengl32sw",
             "qtwebengineprocess", "qt6virtualkeyboard", "qtvirtualkeyboardplugin",
             "qt6webchannel", "qpdf.dll")
# Plugin của Qt Designer (chỉ dùng trong Designer, cần Quick/WebEngine đã bỏ)
_DROP_DIR = ("plugins/designer/",)


def _keep_bin(dest):
    p = dest.lower().replace("\\", "/")
    name = p.split("/")[-1]
    return not any(k in name for k in _DROP_BIN) and not any(d in p for d in _DROP_DIR)


a.binaries = [b for b in a.binaries if _keep_bin(b[0])]
a.datas = [d for d in a.datas if "qtwebengine" not in d[0].lower()
           and "translations/qtwebengine" not in d[0].lower().replace("\\", "/")]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Strike Machine App',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[os.path.join(ROOT, 'assets', 'icons', 'Industrial_Furnace.PNG')],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Strike Machine App',
)

# File của web server: strike_machine/web/server.py khi chạy exe tìm file CẠNH exe
# (thư mục của sys.executable), không phải trong _internal → chép ra sau COLLECT.
# Nguồn: assets/web/. (Để cạnh exe thì sửa html/css/js không cần build lại.)
import shutil

_WEB_FILES = ("Index_SM.html", "Style_SM.css", "Script_SM.js",
              os.path.join("icons", "strike_machine.png"))
_APP_DIR = os.path.join(DISTPATH, 'Strike Machine App')  # noqa: F821 (DISTPATH do PyInstaller cấp)
for _rel in _WEB_FILES:
    _dst = os.path.join(_APP_DIR, _rel)
    os.makedirs(os.path.dirname(_dst), exist_ok=True)
    shutil.copy2(os.path.join(ROOT, 'assets', 'web', _rel), _dst)
