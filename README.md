# Xelias Everything

Xelias Everything 是 Windows 桌面端的 NAS 文件和三维模型检索工具。启动时自动连接 NAS 并同步索引，断线时仍可查看缓存的文件列表和连接状态。

**当前版本 v0.4.10** · [下载 Windows x64 压缩包](https://github.com/ghostltx/Xelias-Everything/releases/download/v0.4.10/Xelias.Everything.zip) · [查看所有版本](https://github.com/ghostltx/Xelias-Everything/releases)

## v0.4.10 更新内容

- **恢复在线更新**。启动时自动检查 GitHub 最新正式版。发现新版后，右上角的更新面板会显示版本说明和下载大小。公开仓库无需 GitHub 账号、Key 或令牌。
- **下载和重启由你确认**。点击「下载更新」查看进度，文件大小和 SHA-256 校验通过后，点击「重启并安装」。安装前会再次校验压缩包。
- **保留配置和索引**。更新时只替换 `Xelias Everything.exe` 和 `_internal`，原程序备份放在安装目录旁。新版未能正常启动时，更新程序会尝试恢复旧版。
- **修复 3DM 预览**。解决部分 Windows 电脑上 `_rhino3dm` 加载 DLL 时初始化失败的问题。新版随附匹配的 x64 Visual C++ 运行库，移除了与它冲突的 Qt 依赖。

### 从 v0.4.9 升级

**v0.4.9 没有在线更新功能，需手动升级一次。** 退出旧程序，将新版完整解压到新的可写目录。把旧目录中的整个 `data` 文件夹复制到新版 EXE 旁，再启动 `Xelias Everything.exe`。请保留新版自带的 `_internal`，避免混入旧版 DLL。

从 v0.4.10 开始，可在右上角点击云下载图标，查看当前版本或手动检查更新。程序长时间运行时也会定期检查。遇到网络异常或 GitHub 限流，可稍后重试或通过「发布页」手动下载。

## v0.4.9 更新内容

- **仅保留 NAS 检索与 UNC 路径**。此版本移除了本地盘搜索与在线更新功能，默认及配置示例改用 UNC 路径（如 `\\192.168.100.61\产品\AI 文件整理`），未映射盘符的电脑也可直接访问。
- **支持通配符搜索**：搜索框支持 `*` 和 `?` 通配符（如 `*.stp`、`part_??.step`），并支持拆词高亮；普通关键词仍按包含匹配。
- **优化加载状态条**：将“正在读取文件列表…”提示移至“当前范围”同一行并固定行高，后台同步改用静默轮询，消除界面跳动与周期性闪烁。
- **修复窗口拖动**：恢复 `pywebviewready` 监听，修复无边框窗口标题栏无法拖动的问题。

## NAS 配置

程序首次运行会把内置的 `NAS 路径配置.md` 复制到 `data/NAS 路径配置.md`。以后修改 `data` 内的文件并重启程序。文件目录和模型目录必须使用带键名的绝对路径。

```text
文件目录 = \\192.168.100.61\产品\AI 文件整理
模型目录 = \\192.168.100.61\产品\模型文件整理
SMB 主机 = 192.168.100.61
```

UNC 路径不需要映射盘符。每台电脑仍需能访问该 SMB 共享，并具有读取权限；首次访问时可能需要 Windows 凭据。

## 使用

在「NAS 文件」或「NAS 模型」中输入文件名关键词，按 Enter 或点击「搜索」。多个关键词用空格分隔，支持 `*`、`?` 通配符（如 `*.stp`）。结果支持列表、网格、排序、类型筛选和右侧预览。按 D 可保存副本，按 I 可打开所在目录。

## 从源码运行

需要 Windows、64 位 Python 3.12 和 Edge WebView2：

```powershell
python -m pip install -r requirements.txt
python desktop.py
```

## Windows 打包

使用 `desktop.spec` 打包。完整包需包含 EXE、`_internal` 和 WebView2 安装程序。首次运行会创建 `data` 目录；跨版本替换程序文件时保留该目录中的 NAS 配置和 SQLite 索引。

打包时可用 `FILE_MODEL_DEPENDENCIES` 指定与打包 Python 版本匹配的模型依赖目录，用 `FILE_MODEL_WEBVIEW2_INSTALLER` 指定 WebView2 安装程序。`FILE_MODEL_VC_REDIST` 可指向新版 x64 Visual C++ 运行库目录（如 `Microsoft.VC143.CRT`），默认从 Windows 的 `System32` 读取运行库。

发布前将 `updater.py` 中的 `VERSION` 与 Git 标签对齐。使用 `python -m PyInstaller desktop.spec` 打包，将 `Xelias Everything` 文件夹连同其下的 EXE 和 `_internal` 压缩为 `Xelias.Everything.zip`，不包含 `data`。上传到 GitHub 正式版，并核对附件的 SHA-256。更新器也兼容 `Xelias-Everything-v版本号-windows.zip` 这一附件名。

界面使用 Lucide、PDF.js 和 Three.js；模型读取使用 rhino3dm 和 Open CASCADE Python 绑定。相关许可文件随源码或依赖包提供。
