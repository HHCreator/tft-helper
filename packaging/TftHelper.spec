# -*- mode: python ; coding: utf-8 -*-
"""把云顶之弈助手打包成一个文件夹（TftHelper.exe 和它用的库）。

    py -m pip install -e ".[build]"
    py -m PyInstaller packaging/TftHelper.spec --noconfirm

结果在 dist/TftHelper/（另外放了 卸载.bat 和 使用说明.txt）。不用单文件模式：单文件每次启动都要先解压到临时目录，
启动慢，也更容易被杀毒软件误报。

开发者功能（tft_helper.dev 和它认画面用的 tft_helper.vod）默认是关的，由 _internal/dev.txt 管（ui/app.py 的 load_dev），
自检和发布流程都会检查打出来的包里它是关着的。多网站核对（tft_helper.kit.check / sites，见 docs/METATFT-KIT.md）
只有命令行工具用，不打包；tactics.tools 的取数（tft_helper.data.tactics）阵容页也用，要打包。
"""

import importlib.util
import os
import re

import yaml
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules
from PyInstaller.utils.win32 import versioninfo as vi

ROOT = os.path.dirname(SPECPATH)
SRC = os.path.join(ROOT, "src")

# exe 的“详细信息”（右键 → 属性 → 详细信息）。代码签名（SignPath）会检查产品名称和产品版本，
# 所以产品名称固定不变，产品版本直接用 src/tft_helper/__init__.py 里的 __version__。
PRODUCT_NAME = "TFT Helper"
with open(os.path.join(SRC, "tft_helper", "__init__.py"), encoding="utf-8") as f:
    VERSION = re.search(r'__version__ = "(.+?)"', f.read()).group(1)
_numbers = [int(n) for n in re.findall(r"\d+", VERSION)[:4]]
VERSION_TUPLE = tuple(_numbers + [0] * (4 - len(_numbers)))

version_info = vi.VSVersionInfo(
    ffi=vi.FixedFileInfo(filevers=VERSION_TUPLE, prodvers=VERSION_TUPLE),
    kids=[
        vi.StringFileInfo([
            # 0804 = 简体中文，04B0 = Unicode
            vi.StringTable("080404B0", [
                vi.StringStruct("FileDescription", "云顶之弈助手"),
                vi.StringStruct("FileVersion", VERSION),
                vi.StringStruct("InternalName", "TftHelper"),
                vi.StringStruct("OriginalFilename", "TftHelper.exe"),
                vi.StringStruct("ProductName", PRODUCT_NAME),
                vi.StringStruct("ProductVersion", VERSION),
                vi.StringStruct("LegalCopyright", "Copyright (c) 2026 Hao. MIT License."),
            ]),
        ]),
        vi.VarFileInfo([vi.VarStruct("Translation", [0x0804, 1200])]),
    ],
)

# 认海克斯用的文字识别（RapidOCR）。老版本的 RapidOCR（1.2.x）把自己的目录加进 sys.path，再按 config.yaml 里的
# module_name 动态导入 ch_ppocr_v3_det 这类顶层模块，PyInstaller 分析不到，要手动加上。
OCR_DIR = os.path.dirname(importlib.util.find_spec("rapidocr_onnxruntime").origin)
ocr_modules = collect_submodules("rapidocr_onnxruntime")
with open(os.path.join(OCR_DIR, "config.yaml"), encoding="utf-8") as f:
    ocr_config = yaml.safe_load(f) or {}
for section in ("Det", "Cls", "Rec"):
    name = (ocr_config.get(section) or {}).get("module_name")
    if name and os.path.isdir(os.path.join(OCR_DIR, name)):
        ocr_modules.append(name)

datas = [
    (os.path.join(SRC, "tft_helper", "assets"), os.path.join("tft_helper", "assets")),
    # RapidOCR 的模型（.onnx）和配置文件放在它自己的包目录里
    *collect_data_files("rapidocr_onnxruntime"),
]
binaries = collect_dynamic_libs("onnxruntime")

# 用不到的大模块，不打进去；多网站核对也不打进去
excludes = [
    "tkinter", "matplotlib", "IPython", "pytest", "setuptools", "pip",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.QtQuick", "PySide6.QtQml",
    "PySide6.QtMultimedia", "PySide6.QtCharts", "PySide6.QtDataVisualization",
    "PySide6.QtPdf", "PySide6.QtSql", "PySide6.QtTest",
    "tft_helper.kit.check",
    "tft_helper.kit.sites",
]

a = Analysis(
    [os.path.join(SPECPATH, "tft_launcher.py")],
    pathex=[SRC, OCR_DIR],
    binaries=binaries,
    datas=datas,
    hiddenimports=["tft_helper.selftest", *ocr_modules],
    excludes=excludes,
    noarchive=False,
)

# 会被顺带收进来、但用不到的大文件：软件渲染的 OpenGL、视频解码、Qt 自带翻译、
# 虚拟键盘输入法插件（会连带 QtQuick / QML）、PDF 图片插件。
DROP = (
    "opengl32sw",
    "opencv_videoio_ffmpeg",
    "/translations/",
    "qtvirtualkeyboard",
    "qt6virtualkeyboard",
    "qt6quick",
    "qt6qml",
    "qt6pdf",
    "/imageformats/qpdf",
)


def _keep(entry):
    name = entry[0].replace("\\", "/").lower()
    return not any(part in name for part in DROP)


a.binaries = [e for e in a.binaries if _keep(e)]
a.datas = [e for e in a.datas if _keep(e)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TftHelper",
    icon=os.path.join(SRC, "tft_helper", "assets", "icon.png"),
    version=version_info,
    console=False,   # 窗口程序，不弹黑色命令行
    upx=False,       # 压缩壳容易被杀毒软件误报
    uac_admin=False,  # 不需要管理员权限
)
coll = COLLECT(exe, a.binaries, a.datas, name="TftHelper", upx=False)

# 程序文件夹里再放两个给用户看的文件：卸载.bat（调用 _internal 里的 uninstall.ps1）和使用说明.txt；_internal 里放 dev.txt。
# .bat 只能是 ASCII + CRLF（cmd 按系统代码页读）；txt 用带 BOM 的 UTF-8，记事本一定能认出中文。
EXTRAS = (
    ("tft-uninstall.bat", "卸载.bat", "ascii"),
    ("README-tft.txt", "使用说明.txt", "utf-8-sig"),
    ("dev.txt", os.path.join("_internal", "dev.txt"), "utf-8-sig"),
)
for source, target, encoding in EXTRAS:
    with open(os.path.join(SPECPATH, source), encoding="utf-8-sig") as f:
        text = f.read().replace("\r\n", "\n").replace("\n", "\r\n")
    with open(os.path.join(DISTPATH, "TftHelper", target), "w", encoding=encoding, newline="") as f:
        f.write(text)
