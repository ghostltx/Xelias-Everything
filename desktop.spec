# -*- mode: python ; coding: utf-8 -*-
import os
from pathlib import Path

root = Path(SPECPATH)
deps = Path(os.environ.get("FILE_MODEL_DEPENDENCIES", root.parent / "model-deps"))
webview_installer = Path(os.environ.get(
    "FILE_MODEL_WEBVIEW2_INSTALLER", deps / "MicrosoftEdgeWebView2RuntimeInstallerX64.exe"
))
assets = ["index.html", "app.js", "style.css", "viewer.html", "viewer.js",
          "lucide.min.js", "pdf.mjs", "pdf.worker.mjs", "model_viewer.js",
          "three.module.js", "three.core.js", "OrbitControls.js", "RoomEnvironment.js",
          "app-icon.ico", "LICENSE-LUCIDE", "LICENSE-PDFJS", "LICENSE-THREE", "apply-update.ps1",
          "NAS 路径配置.md", "使用说明.md"]
dependency_dirs = ["OCP", "rhino3dm", "cadquery_ocp.libs", "vtk.libs",
                   "cadquery_ocp-8.0.1.1.0.dist-info", "rhino3dm-8.35.0.dist-info", "vtk-9.6.2.dist-info"]
a = Analysis([str(root / "desktop.py")], pathex=[], binaries=[],
             datas=[(str(root / name), ".") for name in assets]
             + [(str(webview_installer), "."), *[(str(deps / name), name) for name in dependency_dirs]],
             hiddenimports=[], hookspath=[], hooksconfig={}, runtime_hooks=[],
             excludes=["OCP", "rhino3dm"], noarchive=False, optimize=0)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Xelias Everything", debug=False,
          bootloader_ignore_signals=False, strip=False, upx=True, console=False,
          disable_windowed_traceback=False, argv_emulation=False, target_arch=None,
          codesign_identity=None, entitlements_file=None, icon=[str(root / "app-icon.ico")])
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=True, upx_exclude=[], name="Xelias Everything")
