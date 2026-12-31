# -*- mode: python ; coding: utf-8 -*-
import os
from pathlib import Path
import sys
from PyInstaller.utils.win32 import versioninfo as vi

root = Path(SPECPATH)
sys.path.insert(0, str(root))
from updater import VERSION, EXECUTABLE

version_numbers = tuple(map(int, VERSION.split("."))) + (0,)
version_info = vi.VSVersionInfo(
    ffi=vi.FixedFileInfo(filevers=version_numbers, prodvers=version_numbers),
    kids=[
        vi.StringFileInfo([vi.StringTable("080404B0", [
            vi.StringStruct("FileDescription", "Xelias Everything"),
            vi.StringStruct("OriginalFilename", EXECUTABLE),
            vi.StringStruct("ProductName", "Xelias Everything"),
            vi.StringStruct("FileVersion", VERSION),
            vi.StringStruct("ProductVersion", VERSION),
        ])]),
        vi.VarFileInfo([vi.VarStruct("Translation", [2052, 1200])]),
    ],
)
deps = Path(os.environ.get("FILE_MODEL_DEPENDENCIES", root.parent / "model-deps"))
webview_installer = Path(os.environ.get(
    "FILE_MODEL_WEBVIEW2_INSTALLER", deps / "MicrosoftEdgeWebView2RuntimeInstallerX64.exe"
))
vc_runtime = Path(os.environ.get("FILE_MODEL_VC_REDIST", Path(os.environ["SystemRoot"]) / "System32"))
assets = ["index.html", "app.js", "style.css", "viewer.html", "viewer.js",
          "lucide.min.js", "pdf.mjs", "pdf.worker.mjs", "model_viewer.js",
          "three.module.js", "three.core.js", "OrbitControls.js", "RoomEnvironment.js",
          "app-icon.ico", "LICENSE-LUCIDE", "LICENSE-PDFJS", "LICENSE-THREE",
          "NAS 路径配置.md", "使用说明.md", "apply-update.ps1"]
dependency_dirs = ["OCP", "rhino3dm", "cadquery_ocp.libs", "vtk.libs",
                   "cadquery_ocp-8.0.1.1.0.dist-info", "rhino3dm-8.35.0.dist-info", "vtk-9.6.2.dist-info"]
# The optional Qt hook can load an old MSVCP140 before _rhino3dm. We use WebView2.
a = Analysis([str(root / "desktop.py")], pathex=[],
             binaries=[(str(vc_runtime / name), ".") for name in
                       ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll")],
             datas=[(str(root / name), ".") for name in assets]
             + [(str(webview_installer), "."), *[(str(deps / name), name) for name in dependency_dirs]],
             hiddenimports=[], hookspath=[], hooksconfig={}, runtime_hooks=[],
             excludes=["OCP", "rhino3dm", "PyQt5", "PyQt6", "PySide2", "PySide6"],
             noarchive=False, optimize=0)
a.datas = [item for item in a.datas if "__pycache__" not in Path(item[0]).parts]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Xelias Everything", version=version_info, debug=False,
          bootloader_ignore_signals=False, strip=False, upx=True, console=False,
          disable_windowed_traceback=False, argv_emulation=False, target_arch=None,
          codesign_identity=None, entitlements_file=None, icon=[str(root / "app-icon.ico")])
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=True, upx_exclude=[], name="Xelias Everything")
