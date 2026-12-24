"""启动小窗：建 QApplication、开始下载数据、显示窗口。

只运行一个：已经开着一个时，再打开（双击 TftHelper.exe）只会把开着的那个展开、放到最前面，不会多出一个小窗。
"""

from __future__ import annotations

import getpass
import hashlib
import os
import sys
from importlib import resources

from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from tft_helper.data import ranks as rank_filter
from tft_helper.priority import yield_to_game
from tft_helper.settings import Settings, data_dir
from tft_helper.ui.controller import Controller
from tft_helper.ui.icons import IconCache
from tft_helper.ui.overlay import Overlay
from tft_helper.ui.store import DataStore

APP_NAME = "TftHelper"


def app_icon() -> QIcon:
    """程序图标（青色六边形，src/tft_helper/assets/icon.png，由 packaging/make_icon.py --tft 生成）。"""
    data = resources.files("tft_helper").joinpath("assets/icon.png").read_bytes()
    pixmap = QPixmap()
    pixmap.loadFromData(data, "PNG")
    return QIcon(pixmap)


def instance_name(dev: bool = False) -> str:
    """同一个名字只开一个小窗。开发者模式另用一个名字：公开版开着时也能打开它，不会只把公开版叫出来。"""
    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001 — 取不到用户名时大家共用一个名字，只是多个用户同时开时互相叫出来
        user = "user"
    return ("tft-helper-dev-" if dev else "tft-helper-") + hashlib.sha1(user.encode("utf-8")).hexdigest()[:10]


def notify_running_instance(name: str) -> bool:
    """已经有一个在运行时，让它把小窗叫出来，返回 True。"""
    socket = QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(300):
        return False
    socket.write(b"show")
    socket.flush()
    socket.waitForBytesWritten(300)
    socket.disconnectFromServer()
    return True


def bring_to_front(window: Overlay) -> None:
    window.expand()
    window.show()
    window.raise_()


def load_dev(argv: list[str]) -> object | None:
    """开发者功能（认装备、选路）：只有从源码运行、加了 --dev 或者设置了环境变量 TFT_HELPER_DEV=1 才打开。
    公开发布的 exe 里没有 tft_helper.dev 这个包（见 packaging/TftHelper.spec），这里返回 None。"""
    if "--dev" not in argv and os.environ.get("TFT_HELPER_DEV") != "1":
        return None
    try:
        from tft_helper.dev.features import DevFeatures
    except ImportError:
        return None
    return DevFeatures


def run(argv: list[str] | None = None) -> int:
    argv = list(argv if argv is not None else sys.argv)
    app = QApplication.instance() or QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(True)

    dev_class = load_dev(argv[1:])
    name = instance_name(dev=dev_class is not None)
    if notify_running_instance(name):
        return 0
    server = QLocalServer()
    QLocalServer.removeServer(name)   # 上次异常退出留下的
    server.listen(name)

    settings = Settings.default()
    store = DataStore(ranks=settings.get("ranks") or rank_filter.DEFAULT_RANKS)
    icons = IconCache.online(data_dir() / "icons")
    app.aboutToQuit.connect(icons.shutdown)
    window = Overlay(store, icons=icons, settings=settings)
    window.setWindowIcon(app_icon())
    controller = Controller(window, dev=dev_class(window) if dev_class else None)
    app.aboutToQuit.connect(controller.shutdown)
    yield_to_game()   # 低优先级 + 效率模式：游戏要用 CPU 时先让游戏跑

    def on_connection() -> None:
        while server.hasPendingConnections():
            server.nextPendingConnection().close()
        bring_to_front(window)

    server.newConnection.connect(on_connection)
    window.place_default()
    window.show()
    store.refresh()
    controller.start()
    code = app.exec()
    server.close()
    return code
