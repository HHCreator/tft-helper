"""启动小窗：建 QApplication、开始下载数据、显示窗口。"""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from tft_helper.data import ranks as rank_filter
from tft_helper.settings import Settings, data_dir
from tft_helper.ui.icons import IconCache
from tft_helper.ui.overlay import Overlay
from tft_helper.ui.store import DataStore


def run(argv: list[str] | None = None) -> int:
    app = QApplication.instance() or QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("TftHelper")
    app.setQuitOnLastWindowClosed(True)
    settings = Settings.default()
    store = DataStore(ranks=settings.get("ranks") or rank_filter.DEFAULT_RANKS)
    icons = IconCache.online(data_dir() / "icons")
    app.aboutToQuit.connect(icons.shutdown)
    window = Overlay(store, icons=icons, settings=settings)
    window.place_default()
    window.show()
    store.refresh()
    return app.exec()
