"""小窗开着、刚被点过、盖在卡片上的时候，还能不能认出海克斯：真的窗口、真的截图、真的鼠标。

只在 Windows 上、设置了 TFT_HELPER_WINDOWS_E2E=1 时跑，而且要单独跑这一个文件（别的测试把 Qt 设成了不显示窗口）：
GitHub Actions 的 Windows 机器上是单独的一步。把 python.exe 复制成 TFTClient-Win64-Shipping.exe，用它开一个画着三张海克斯的
窗口当游戏，再开真的小窗，用鼠标点它、把它挪到卡片上。

反过来也看一下：小窗是置顶的，它自己弹出来的对话框、更新窗口不能被它盖住。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tft_helper.data.models import Augment
from tft_helper.vision import screen
from tft_helper.vision.augments import AugmentIndex
from tft_helper.vision.titles import SPACING, TITLE_Y, title_rect

FIRST = ("Blind Box II", "Booster Pack", "Cheat Code")
SECOND = ("Golden Egg", "Money Tree", "Soul Awakening")
THIRD = ("Featherweights", "Pandora's Bench", "Heavy Is The Crown")

GAME = r"""
import sys, threading
from PySide6.QtCore import QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QApplication, QWidget

SPACING, TITLE_Y = float(sys.argv[3]), float(sys.argv[4])


class Game(QWidget):
    said = Signal(str)
    names = []

    def show_cards(self, line):
        self.names = [n for n in line.split("|") if n]
        self.repaint()

    def paintEvent(self, event):
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor(120, 70, 170))
        for i, name in enumerate(self.names):
            cx = w / 2 + (i - 1) * SPACING * h
            p.fillRect(QRectF(cx - 0.13 * h, 0.28 * h, 0.26 * h, 0.46 * h), QColor(10, 8, 24))
            font = QFont("Segoe UI", weight=QFont.Weight.Bold)
            font.setPixelSize(round(0.022 * h))
            p.setFont(font)
            p.setPen(QColor(245, 235, 210))
            p.drawText(QRectF(cx - 0.13 * h, (TITLE_Y - 0.02) * h, 0.26 * h, 0.04 * h), Qt.AlignmentFlag.AlignCenter, name)
        p.end()


app = QApplication([])
w = Game()
w.said.connect(w.show_cards)
w.setWindowTitle("Teamfight Tactics")
w.resize(int(sys.argv[1]), int(sys.argv[2]))
w.move(10, 40)
w.show()
w.raise_()
w.activateWindow()
threading.Thread(target=lambda: [w.said.emit(line.strip()) for line in sys.stdin], daemon=True).start()
QTimer.singleShot(800, lambda: print("ready", flush=True))
app.exec()
"""

pytestmark = pytest.mark.skipif(sys.platform != "win32" or os.environ.get("TFT_HELPER_WINDOWS_E2E") != "1",
                                reason="只在 GitHub Actions 的 Windows 机器上跑（会往 Python 目录里复制文件）")


def click(x: float, y: float) -> None:
    """真的鼠标点一下（屏幕物理像素）。"""
    import ctypes

    user32 = ctypes.windll.user32
    user32.SetCursorPos(round(x), round(y))
    for event in (0x0002, 0x0004):      # 左键按下、松开
        time.sleep(0.05)
        user32.mouse_event(event, 0, 0, 0, 0)


@pytest.fixture
def game(tmp_path):
    import ctypes

    fake_exe = Path(sys.executable).with_name("TFTClient-Win64-Shipping.exe")
    shutil.copy2(sys.executable, fake_exe)
    script = tmp_path / "game.py"
    script.write_text(GAME, encoding="utf-8")
    width, height = (ctypes.windll.user32.GetSystemMetrics(i) for i in (0, 1))
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}   # 要真的窗口
    child = subprocess.Popen([str(fake_exe), str(script), str(width - 20), str(min(height - 90, round((width - 20) / 1.4))),
                              str(SPACING), str(TITLE_Y)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env, text=True)
    try:
        assert child.stdout.readline().strip() == "ready"
        yield child
    finally:
        child.kill()
        child.wait(10)
        for _ in range(20):
            try:
                fake_exe.unlink()
                break
            except PermissionError:
                time.sleep(0.25)


def test_reads_the_cards_with_our_window_open_clicked_and_on_top(game):
    from PySide6.QtWidgets import QApplication

    from tft_helper.settings import Settings
    from tft_helper.ui.controller import Controller
    from tft_helper.ui.overlay import Overlay
    from tft_helper.ui.store import DataStore

    app = QApplication.instance() or QApplication([])
    if app.platformName() != "windows":
        pytest.skip("要真的窗口：单独跑这个文件")

    def wait(condition, timeout: float = 15.0) -> float | None:
        """等到 condition 成立，返回等了几秒。"""
        started = time.monotonic()
        while time.monotonic() - started < timeout:
            app.processEvents()
            if condition():
                return time.monotonic() - started
            time.sleep(0.01)
        return None

    def cards(names) -> float | None:
        """让游戏摆出这几张卡（空的是收起来），返回多久以后认对了。"""
        game.stdin.write("|".join(names) + "\n")
        game.stdin.flush()
        return wait(lambda: [c.augment.name for c in controller.worker.view.cards] == list(names))

    def front() -> int:
        api = screen._win32()
        return api.pid_of(api.foreground())

    window = Overlay(DataStore(), settings=Settings(None), on_quit=lambda: None)
    controller = Controller(window)
    controller.worker.index = AugmentIndex([Augment(f"DA_{n}", n, "Gold", "", "A") for n in (*FIRST, *SECOND, *THIRD)])
    took = {}
    try:
        window.resize(330, 400)
        window.show()
        assert wait(lambda: screen.find_game_window() is not None) is not None
        g = screen.find_game_window().rect
        dpr = window.devicePixelRatioF()
        window.move(round((g.left + 5) / dpr), round((g.top + g.height - 150) / dpr))      # 左下角：不挡卡片的名字
        click(g.left + g.width - 30, g.top + g.height - 30)
        assert wait(lambda: front() == game.pid) is not None
        controller.start()
        assert wait(lambda: controller.worker.watcher is not None and controller.worker.watcher.ocr_count > 0) is not None

        took["游戏在前台"] = cards(FIRST)
        assert took["游戏在前台"] is not None, controller.worker.view
        assert wait(controller.badges.isVisible) is not None       # 后台线程先换 view 再通知界面，标签会晚一点出来
        assert cards(()) is not None

        corner = window.frameGeometry()
        click((corner.left() + 120) * dpr, (corner.top() + 18) * dpr)            # 点小窗的标题栏：前台变成小窗
        assert wait(lambda: front() == os.getpid()) is not None
        took["刚点过小窗"] = cards(SECOND)
        assert took["刚点过小窗"] is not None, controller.worker.view
        assert cards(()) is not None

        last = title_rect(1, g)                                                  # 挪到最右边那张的名字上
        window.move(round((last.left + 20) / dpr), round((last.top - 150) / dpr))
        assert wait(lambda: window.frameGeometry().contains(round((last.left + 60) / dpr), round((last.top + 5) / dpr))) is not None
        took["盖住一张的名字"] = cards(THIRD)
        assert took["盖住一张的名字"] is not None, controller.worker.view
        assert window.chip.isVisibleTo(window)                                    # 自己让开了
        assert cards(()) is not None
        assert wait(lambda: window.panel.isVisibleTo(window)) is not None         # 选完又展开
    finally:
        print("摆出来到认对（秒）：", {k: v and round(v, 2) for k, v in took.items()})
        controller.shutdown()
        window.close()
    assert max(took.values()) < 3


def test_our_dialogs_open_in_front_of_our_window():
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from tft_helper import update
    from tft_helper.settings import Settings
    from tft_helper.ui.controller import Dialogs
    from tft_helper.ui.overlay import Overlay
    from tft_helper.ui.store import DataStore
    from tft_helper.ui.updater import UpdateDialog

    app = QApplication.instance() or QApplication([])
    if app.platformName() != "windows":
        pytest.skip("要真的窗口：单独跑这个文件")
    window = Overlay(DataStore(), settings=Settings(None), on_quit=lambda: None)
    window.resize(420, 680)
    window.move(60, 20)
    window.show()
    dialogs = Dialogs(window)
    front = {}

    def look(name: str, box) -> None:
        """box 是不是在小窗前面；点两下露在外面的小窗标题栏，每点一下再看一次。"""
        def order() -> bool:
            until = time.monotonic() + 0.4
            while time.monotonic() < until:
                app.processEvents()
                time.sleep(0.01)
            found = screen._win32().top_windows()                # 从最前面的开始
            return found.index(int(box.winId())) < found.index(int(window.winId()))

        front[name], dpr = [order()], window.devicePixelRatioF()
        for _ in range(2):
            click((window.x() + 120) * dpr, (window.y() + 18) * dpr)
            front[name].append(order())

    def look_and_close(name: str) -> None:
        box = app.activeModalWidget()
        look(name, box)
        box.reject()

    try:
        QTimer.singleShot(500, lambda: look_and_close("说一句"))
        dialogs.info("已经是最新版本。")
        QTimer.singleShot(500, lambda: look_and_close("问一句"))
        assert dialogs.ask("没查到最新版本。", "打开下载页", "关闭", warning=True) is False
        dialog = UpdateDialog(update.Release("99.0.0", "v99.0.0", "https://github.com/x"), parent=window)
        dialog.show()
        look("更新窗口", dialog)
        assert app.activeWindow() is window                       # 不是模态的：更新时小窗照样能用
        dialog.close()
    finally:
        window.close()
    assert front == {name: [True] * 3 for name in ("说一句", "问一句", "更新窗口")}
