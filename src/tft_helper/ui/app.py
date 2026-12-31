"""启动小窗：建 QApplication、开始下载数据、显示窗口。

只运行一个：已经开着一个时，再打开（双击 TftHelper.exe）只会把开着的那个展开、放到最前面，不会多出一个小窗。
"""

from __future__ import annotations

import getpass
import hashlib
import os
import sys
import unicodedata
from importlib import resources
from pathlib import Path

from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from tft_helper import update
from tft_helper.data import ranks as rank_filter
from tft_helper.data.tactics import TacticsClient
from tft_helper.priority import take_turns, yield_to_game
from tft_helper.settings import Settings, data_dir
from tft_helper.ui.controller import Controller
from tft_helper.ui.icons import IconCache
from tft_helper.ui.overlay import Overlay
from tft_helper.ui.store import DataStore

APP_NAME = "TftHelper"
SWITCH = "dev.txt"                     # 打包的程序里 _internal 文件夹中的开关文件（packaging/dev.txt）
SWITCH_LINE = "开发者功能"


def app_icon() -> QIcon:
    """程序图标（青色六边形，src/tft_helper/assets/icon.png，由 packaging/make_icon.py --tft 生成）。"""
    data = resources.files("tft_helper").joinpath("assets/icon.png").read_bytes()
    pixmap = QPixmap()
    pixmap.loadFromData(data, "PNG")
    return QIcon(pixmap)


def instance_name(dev: bool = False) -> str:
    """同一个名字只开一个小窗。开发者模式另用一个名字：平时的小窗开着时也能打开它，不会只把平时的叫出来。"""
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


def switched_on(folder: Path | None = None) -> bool:
    """打包的程序里，开关文件写着“开发者功能=1”。没有这个文件、写的是别的，都算关着；从源码运行时不看它。"""
    if folder is None:
        if not getattr(sys, "frozen", False):
            return False
        folder = Path(getattr(sys, "_MEIPASS", ""))
    try:
        raw = (folder / SWITCH).read_bytes()
    except OSError:
        return False
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:          # 记事本存成了 ANSI
        text = raw.decode("gbk", "replace")
    for line in unicodedata.normalize("NFKC", text).splitlines():      # 全角的“＝１”也认
        name, _, value = line.partition("=")
        if name.strip() == SWITCH_LINE:
            return value.strip().lower() in ("1", "开", "on", "true")
    return False


def load_dev(argv: list[str]) -> object | None:
    """开发者功能（认装备、选路、合奏、实时建议）默认关着：加了 --dev、设置了环境变量 TFT_HELPER_DEV=1，
    或者打包的程序里开关文件写着 1，才打开。"""
    if "--dev" not in argv and os.environ.get("TFT_HELPER_DEV") != "1" and not switched_on():
        return None
    try:
        from tft_helper.dev.features import DevFeatures
    except ImportError:                 # 缺了东西：照平时的样子打开（自检会报错）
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

    def leave() -> None:
        app.exit(0)   # 不用 quit：quit 要每个窗口都答应关，正在更新的窗口会先当成取消，这一下就退不出去

    window = Overlay(store, on_quit=leave, icons=icons, settings=settings, tactics=TacticsClient)
    window.setWindowIcon(app_icon())
    controller = Controller(window, dev=dev_class(window) if dev_class else None, quit=leave)
    app.aboutToQuit.connect(controller.shutdown)
    yield_to_game()   # 低优先级 + 效率模式：游戏要用 CPU 时先让游戏跑
    take_turns()      # 界面、认画面、下载几个线程轮着跑时，别互相等太久

    def on_connection() -> None:
        while server.hasPendingConnections():
            server.nextPendingConnection().close()
        bring_to_front(window)

    server.newConnection.connect(on_connection)
    window.place_default()
    window.show()
    store.refresh()
    controller.start(update.take_updated_from())
    code = app.exec()
    server.close()
    return code
