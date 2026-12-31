"""打包后的自检：`TftHelper.exe --self-test`。

在没有界面的环境里（GitHub Actions）检查 exe 里该带的东西都带上了：图标、界面能建出来、
英雄头像用的 PNG 能读、联网用的 httpx 在、更新和卸载脚本在、开发者功能默认关着（打开时那几页建得出来）、
找游戏窗口用的系统函数能用、文字识别模型能加载并认出中文的海克斯名称和装备名称。
不联网，不写任何文件（除非设置了 TFT_HELPER_SELFTEST_REPORT，把结果写到那个文件里方便 CI 查看）。
返回 0 表示通过。
"""

from __future__ import annotations

import os
import sys
import traceback


def _checks(report: list[str]) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import httpx
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QColor, QImage, QPixmap
    from PySide6.QtWidgets import QApplication

    from tft_helper import __version__
    from tft_helper.settings import Settings
    from tft_helper.ui.app import app_icon
    from tft_helper.ui.icons import IconCache
    from tft_helper.ui.overlay import Overlay
    from tft_helper.ui.store import DataStore

    report.append(f"云顶之弈助手 {__version__}，Python {sys.version.split()[0]}，frozen={getattr(sys, 'frozen', False)}，"
                  f"httpx {httpx.__version__}")
    app = QApplication.instance() or QApplication(sys.argv[:1])
    if app_icon().isNull():
        raise RuntimeError("图标没打包进去")

    # 不联网的数据和头像（不下载），设置只放内存（不写文件）
    window = Overlay(DataStore(), icons=IconCache(), settings=Settings(None), on_quit=lambda: None)
    window.place_default()
    window.show()
    app.processEvents()
    if not window.isVisible():
        raise RuntimeError("小窗没显示出来")
    window.collapse()
    window.expand()
    app.processEvents()
    window.close()
    report.append("界面：小窗能创建、缩小、展开")

    # 英雄头像是 MetaTFT 图床给的 PNG
    image = QImage(8, 8, QImage.Format.Format_RGB32)
    image.fill(QColor("#3a9cff"))
    raw = QByteArray()
    buffer = QBuffer(raw)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    pixmap = QPixmap()
    if not pixmap.loadFromData(bytes(raw), "PNG"):
        raise RuntimeError("读不了 PNG 图片（Qt 的图片插件没打包进去）")
    report.append("头像图片：PNG 能读")

    from tft_helper import uninstall, update

    for name, script in (("更新脚本", update.script_bytes()), ("卸载脚本", uninstall.script_bytes())):
        if not script.startswith(b"\xef\xbb\xbf"):
            raise RuntimeError(f"{name}没打包进去，或者不是带 BOM 的 UTF-8")
        report.append(f"{name}：已打包")
    _check_dev(report)
    _check_windows(report)
    _check_ocr(report)


def _check_dev(report: list[str]) -> None:
    """开发者功能默认关着；打开时那几页建得出来（打包时漏了什么，这里会报错）。不看屏幕，也不下载。"""
    import importlib.util

    from tft_helper.dev.features import DevFeatures
    from tft_helper.settings import SWITCH, Settings, switched_on
    from tft_helper.ui.app import load_dev
    from tft_helper.ui.icons import IconCache
    from tft_helper.ui.overlay import Overlay
    from tft_helper.ui.store import DataStore

    if getattr(sys, "frozen", False):
        if not os.path.isfile(os.path.join(sys._MEIPASS, SWITCH)):
            raise RuntimeError(f"开关文件 {SWITCH} 没打包进去")
        if importlib.util.find_spec("tft_helper.kit.sites") is not None:
            raise RuntimeError("多网站核对（tft_helper.kit.sites）被打包进去了")
    if switched_on():
        raise RuntimeError("开发者功能要默认关着")
    if load_dev(["--dev"]) is not DevFeatures:
        raise RuntimeError("开发者功能打不开")
    window = Overlay(DataStore(), icons=IconCache(), settings=Settings(None), on_quit=lambda: None)
    before = len(window.tab_buttons)
    dev = DevFeatures(window)
    pages = [button.text() for button in window.tab_buttons[before:]]
    dev.close()
    window.close()
    if pages != ["选路", "合奏", "实时"]:
        raise RuntimeError(f"开发者功能的几页不对：{pages}")
    report.append(f"开发者功能：默认关着；打开时多出 {'、'.join(pages)}")


def _check_windows(report: list[str]) -> None:
    """找游戏窗口用的系统函数（进程列表、窗口列表、显示器）在打包后的 exe 里能用。"""
    if sys.platform != "win32":
        report.append("找游戏窗口：不是 Windows，跳过")
        return
    from tft_helper.vision.screen import _win32, diagnose, find_game_window

    api = _win32()
    names = api.process_names()
    if not names:
        raise RuntimeError("列不出进程（找游戏窗口要用）")
    windows = api.windows()
    window = find_game_window()
    diag = diagnose()
    if diag.error:
        raise RuntimeError(f"窗口信息拿不到：{diag.error}")
    found = f"找到了 {window.exe}" if window else "没开游戏"
    report.append(f"找游戏窗口：{len(names)} 个进程、{len(windows)} 个窗口，{found}，显示器 {diag.monitor}")


def _check_ocr(report: list[str]) -> None:
    """局内认海克斯、装备用的截图和文字识别：模型要能加载，并认出画着中文海克斯名称、装备名称的图。"""
    import time

    from PIL import Image, ImageDraw, ImageFont

    from tft_helper.data.models import Augment, Item
    from tft_helper.vision.augments import AugmentIndex, detect_cards
    from tft_helper.vision.items import SPACING, ItemIndex, detect_items, item_band
    from tft_helper.vision.ocr import create_engine, release_engine
    from tft_helper.vision.screen import Rect, make_grabber

    if sys.platform == "win32":
        try:
            grabber = make_grabber()
            try:
                shot = grabber.grab(Rect(0, 0, 32, 16))
            finally:
                grabber.close()
            report.append(f"截图：{type(grabber).__name__} 正常，{shot.size}")
        except Exception as exc:  # noqa: BLE001 — 没有桌面的环境里截不到图，不算打包问题
            report.append(f"截图：失败（{exc}）")

    started = time.monotonic()
    engine = create_engine()
    report.append(f"文字识别：加载 {time.monotonic() - started:.1f} 秒")
    font, small = _cjk_font(ImageFont, 40), _cjk_font(ImageFont, 18)
    if font is None or small is None:
        report.append("文字识别：这台机器没有中文字体，跳过识别测试图")
        release_engine(engine)
        return
    names = ("珠光莲花", "作弊码")
    image = Image.new("RGB", (900, 120), (24, 28, 40))
    draw = ImageDraw.Draw(image)
    for i, name in enumerate(names):
        draw.text((120 + 400 * i, 40), name, font=font, fill=(240, 230, 210))
    # 选装备时面板上写名字的那一条，大小和 1920×1080 的游戏里一样
    items = ("无尽之刃", "饮血剑", "光明版蓝霸符")
    band = item_band(1920, 1080)
    strip = Image.new("RGB", (band.width, band.height), (31, 45, 60))
    draw = ImageDraw.Draw(strip)
    for i, name in enumerate(items):
        draw.text((band.width / 2 + (i - 1) * SPACING * 1080, band.height / 2), name, font=small, fill=(238, 232, 216), anchor="mm")
    started = time.monotonic()
    lines, item_lines = engine.recognize(image), engine.recognize(strip)
    release_engine(engine)
    text = " ".join(line.text for line in [*lines, *item_lines])
    report.append(f"识别测试图：{text!r}，{time.monotonic() - started:.2f} 秒")
    index = AugmentIndex([Augment(f"a{i}", name, tier="A") for i, name in enumerate(names)])
    cards = detect_cards(lines, index, 1080)
    if [c.match.augment.name for c in cards] != list(names):
        raise RuntimeError("文字识别没认出测试图里的海克斯名称")
    report.append("认海克斯：测试图里的两张都认出来了")
    item_index = ItemIndex([Item(f"i{i}", name, "craftable") for i, name in enumerate(items)])
    found = detect_items(item_lines, item_index, band, 1080)
    if found is None or [m.item.name for m in found.cards.values()] != list(items):
        raise RuntimeError("文字识别没认出测试图里的装备名称")
    report.append("认装备：测试图里的三件都认出来了")


def _cjk_font(image_font, size: int):
    """Windows 自带的中文字体（微软雅黑、黑体），别的系统试几个常见的。"""
    windir = os.environ.get("WINDIR") or r"C:\Windows"
    candidates = [os.path.join(windir, "Fonts", name) for name in ("msyh.ttc", "msyh.ttf", "simhei.ttf", "simsun.ttc")]
    candidates += ["/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                   "/System/Library/Fonts/PingFang.ttc"]
    for path in candidates:
        if os.path.exists(path):
            try:
                return image_font.truetype(path, size)
            except OSError:
                continue
    return None


def run() -> int:
    report: list[str] = []
    code = 0
    try:
        _checks(report)
        report.append("自检通过")
    except Exception:  # noqa: BLE001 — 任何问题都写进报告
        report.append("自检失败：\n" + traceback.format_exc())
        code = 1
    text = "\n".join(report)
    path = os.environ.get("TFT_HELPER_SELFTEST_REPORT")
    if path:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    if sys.stdout is not None:
        print(text)
    return code
