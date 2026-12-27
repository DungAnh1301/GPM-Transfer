# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from runpy import run_path
from PyInstaller.utils.win32 import versioninfo as vi

root = Path(SPECPATH)
assets = root / 'build' / 'windows'
version = run_path(str(root / 'app_version.py'))['VERSION']
numbers = tuple(map(int, version.split('.'))) + (0,)
strings = {
    'FileDescription': 'GPM Transfer',
    'FileVersion': version + '.0',
    'InternalName': 'GPM-Transfer',
    'OriginalFilename': 'GPM-Transfer.exe',
    'ProductName': 'GPM Transfer',
    'ProductVersion': version,
}
info = vi.VSVersionInfo(
    ffi=vi.FixedFileInfo(filevers=numbers, prodvers=numbers),
    kids=[
        vi.StringFileInfo([vi.StringTable('040904B0', [vi.StringStruct(k, v) for k, v in strings.items()])]),
        vi.VarFileInfo([vi.VarStruct('Translation', [1033, 1200])]),
    ],
)

a = Analysis(
    ['main.py'],
    # Loaded by cryptography's compiled backend, outside Python's import graph.
    hiddenimports=['_cffi_backend'],
    datas=[('HUONG_DAN.txt', '.'), ('THIRD_PARTY_NOTICES.txt', '.'), (str(assets / 'UpdateHelper.exe'), '.')],
    excludes=['PyQt5', 'PyQt6', 'tkinter', 'numpy', 'PySide6.QtWebEngineCore', 'PySide6.QtQml',
              'PySide6.QtQuick', 'PySide6.QtTest', 'IPython', 'matplotlib', 'scipy', 'pandas'],
)

# The application draws Qt Widgets and SVG icons. The stock Qt hooks also
# collect the virtual keyboard, its QML runtime, PDF viewer and software GL.
def needed(filename):
    path = filename.replace('\\', '/').lower()
    if path.startswith('pyside6/plugins/'):
        return path.removeprefix('pyside6/plugins/') in {
            'platforms/qwindows.dll', 'platforms/qoffscreen.dll', 'styles/qmodernwindowsstyle.dll',
            'imageformats/qico.dll', 'imageformats/qsvg.dll', 'iconengines/qsvgicon.dll',
            'tls/qschannelbackend.dll', 'networkinformation/qnetworklistmanager.dll',
        }
    return not path.startswith(('pyside6/translations/', 'pyside6/qt6qml', 'pyside6/qt6quick',
                                'pyside6/qt6pdf', 'pyside6/qt6virtualkeyboard', 'pyside6/qt6opengl',
                                'pyside6/opengl32sw.dll'))


exe = EXE(
    PYZ(a.pure), a.scripts,
    [entry for entry in a.binaries if needed(entry[0])],
    [entry for entry in a.datas if needed(entry[0])],
    name='GPM-Transfer', console=False, upx=False,
    icon=str(assets / 'GPM-Transfer.ico'), version=info,
)
