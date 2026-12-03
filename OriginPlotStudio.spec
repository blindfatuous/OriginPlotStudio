from pathlib import Path
from PyInstaller.utils.hooks import collect_dynamic_libs, copy_metadata

root = Path(SPECPATH)
engine = root / 'studio_engine'
native = root / 'native' / 'bin'
host_files = ('WindowHost.exe', 'Microsoft.Web.WebView2.Core.dll',
              'Microsoft.Web.WebView2.WinForms.dll', 'WebView2Loader.dll',
              'WebView2-LICENSE.txt', 'WebView2-NOTICE.txt')
datas = [(str(root / 'ui' / 'dist'), 'ui/dist'),
         (str(root / 'version.json'), '.'),
         (str(root / 'assets' / 'app.ico'), 'assets'),
         (str(engine / 'config.json'), 'studio_engine'),
         (str(engine / 'release_template_manifest.json'), 'studio_engine'),
         (str(engine / 'release_templates'), 'studio_engine/release_templates')]
datas += [(str(native / name), 'native/bin') for name in host_files]
datas += [(str(root / 'packaging' / 'bin' / 'UpdateHandoff.exe'), 'packaging/bin')]
datas += copy_metadata('NewareNDA') + copy_metadata('xmltodict')
binaries = collect_dynamic_libs('OriginExt')
analysis = Analysis(
    [str(root / 'desktop.py')], pathex=[str(root)], datas=datas, binaries=binaries,
    hiddenimports=['pythoncom', 'pywintypes', 'win32com.client', 'win32timezone',
                   'originpro', 'OriginExt', 'openpyxl', 'xlrd'],
    excludes=['tkinter', 'matplotlib', 'scipy', 'IPython', 'PySide6', 'PyQt6', 'PyQt5', 'webview'],
)
exe = EXE(
    PYZ(analysis.pure), analysis.scripts, analysis.binaries, analysis.datas, [],
    name='OriginPlotStudio', console=False, upx=False, runtime_tmpdir='.',
    icon=str(root / 'assets' / 'app.ico'),
)
