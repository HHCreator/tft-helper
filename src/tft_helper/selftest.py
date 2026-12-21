"""打包后的自检：`TftHelper.exe --self-test`。

在没有界面的环境里（GitHub Actions）检查 exe 里该带的东西都带上了：图标、界面能建出来、
英雄头像用的 PNG 能读、联网用的 httpx 在。不联网，不写任何文件（除非设置了 TFT_HELPER_SELFTEST_REPORT，
把结果写到那个文件里方便 CI 查看）。返回 0 表示通过。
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
