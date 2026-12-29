"""小窗 ⋯ 菜单里的事和局内认海克斯：Overlay 只发信号，这里接着做。

- 局内显示海克斯、装备评级：后台线程认海克斯三选一、选装备的面板（ui/live.py），认出来就在游戏上画档位（ui/badges.py），
  “海克斯”页、“装备”页的装备榜最上面也列出来；菜单里可以关掉（记在设置里），关掉时线程停下、放掉文字识别引擎；
- 小窗盖住了海克斯的名字时认不出来：小窗先缩成小按钮让开，选完 BACK_MS 毫秒以后再展开（菜单里可以关掉）；
- 保存识别截图：等 CAPTURE_DELAY_S 秒（先切回游戏）再截，存到 %LOCALAPPDATA%\\tft-helper\\captures，排查认不出来时用；
- 检查更新：后台线程问 GitHub，结果用对话框告诉用户，有新版本时可以打开下载页；
- 卸载（只有打包后的程序才有）：问一下，确定就交给 uninstall.ps1，程序马上退出。
- 开发者功能（认装备推荐阵容、选路，tft_helper.dev）：打开了开发者模式时才有，平时关着（ui/app.py 的 load_dev）。
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QRect, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from tft_helper import __version__, update
from tft_helper import uninstall as uninstaller
from tft_helper.data.snapshot import Snapshot
from tft_helper.settings import data_dir
from tft_helper.ui.badges import AugmentBadges, ItemBadges
from tft_helper.ui.live import AugmentWorker
from tft_helper.ui.overlay import Overlay
from tft_helper.vision.titles import SLOTS, title_rect
from tft_helper.vision.watcher import AugmentView, save_capture

logger = logging.getLogger(__name__)

TITLE = "云顶之弈助手"
# “保存识别截图”点了以后等几秒再截：点菜单时游戏不在前台（全屏的游戏还会缩下去），留时间切回游戏
CAPTURE_DELAY_S = 5
# 三选一的卡看不见多久以后，让开的小窗再展开：刷新、收起来看一眼棋盘时别来回闪
BACK_MS = 1500


class Dialogs:
    """对话框（测试里换成假的）。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        self.parent = parent

    def info(self, text: str) -> None:
        QMessageBox.information(self.parent, TITLE, text)

    def ask(self, text: str, yes: str, no: str = "取消", *, warning: bool = False) -> bool:
        box = QMessageBox(QMessageBox.Icon.Warning if warning else QMessageBox.Icon.Question, TITLE, text,
                          QMessageBox.StandardButton.NoButton, self.parent)
        yes_button = box.addButton(yes, QMessageBox.ButtonRole.AcceptRole)
        box.addButton(no, QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is yes_button


def open_url(url: str) -> None:
    QDesktopServices.openUrl(QUrl(url))


class Controller(QObject):
    _update_done = Signal(object, str)   # Release | None, 出错时的说明

    def __init__(
        self,
        window: Overlay,
        *,
        worker: AugmentWorker | None = None,
        badges: AugmentBadges | None = None,
        item_badges: ItemBadges | None = None,
        dialogs: Dialogs | None = None,
        check_update: Callable[[], update.Release | None] = update.check,
        app_folder: Callable[[], Path | None] = uninstaller.app_folder,
        launch_uninstall: Callable[[Path], object] = uninstaller.launch,
        open_url: Callable[[str], None] = open_url,
        captures: Path | None = None,
        quit: Callable[[], None] | None = None,
        dev: object | None = None,
        capture_delay: int = CAPTURE_DELAY_S,
    ) -> None:
        super().__init__(window)
        self.window = window
        self.worker = worker or AugmentWorker()
        self.badges = badges or AugmentBadges()
        self.item_badges = item_badges or ItemBadges(window.store, window.icons)
        self.dialogs = dialogs or Dialogs(window)
        self._check_update = check_update
        self._app_folder = app_folder
        self._launch_uninstall = launch_uninstall
        self._open_url = open_url
        self.captures = captures or (data_dir() / "captures")
        self._quit = quit or QApplication.quit
        self.dev = dev                       # 开发者功能（tft_helper.dev 里的认装备），没有时是 None
        self.checking = False
        self.capture_delay = capture_delay
        self.capture_left = 0                # 保存识别截图还剩几秒
        self.capture_timer = QTimer(self)
        self.capture_timer.setInterval(1000)
        self.capture_timer.timeout.connect(self._capture_tick)

        self.worker.window = int(window.winId())
        self.back_timer = QTimer(self)
        self.back_timer.setSingleShot(True)
        self.back_timer.setInterval(BACK_MS)
        self.back_timer.timeout.connect(window.step_back)

        window.badges_toggled.connect(self.set_badges)
        window.save_capture.connect(self.save_capture)
        window.check_update.connect(self.check_update)
        window.open_download.connect(lambda: self._open_url(update.DOWNLOAD_PAGE))
        window.uninstall.connect(self.uninstall)
        window.store.loaded.connect(self._on_loaded)
        self.worker.changed.connect(self._on_view)
        self._update_done.connect(self._on_update_done)
        window.uninstall_action.setVisible(self._app_folder() is not None)
        if dev is not None:
            window.dev_action.setVisible(True)
            window.dev_items_toggled.connect(dev.set_enabled)

    # ---- 局内海克斯、装备评级 ----
    def start(self) -> None:
        """程序启动时：开着就开始看游戏画面（找不到游戏窗口时只是每半秒问一下窗口在不在）。"""
        if self.window.badges_enabled:
            self.worker.start()
        self.window.set_live(self.worker.view)

    def set_badges(self, on: bool) -> None:
        if on:
            self.worker.start()
        else:
            self.worker.stop()
            self._hide_badges()

    def _hide_badges(self) -> None:
        self.badges.show_view(None)
        self.item_badges.show_view(None)

    def _on_loaded(self, snap: Snapshot) -> None:
        self.worker.set_snapshot(snap)

    def _on_view(self, view: AugmentView) -> None:
        shown = view if self.window.badges_action.isChecked() else None
        self.badges.show_view(shown)
        self.item_badges.show_view(shown)
        self._make_room(view)
        self.window.set_live(view)

    def _make_room(self, view: AugmentView) -> None:
        """小窗挡住了海克斯的名字就让开，三选一结束了再回来。"""
        if view.blocked and view.game is not None:
            self.back_timer.stop()
            dpr = self.badges.dpr()
            self.window.step_aside([QRect(round(r.left / dpr), round(r.top / dpr), round(r.width / dpr), round(r.height / dpr))
                                    for r in (title_rect(slot, view.game) for slot in SLOTS)])
        elif view.visible:
            self.back_timer.stop()
        elif not self.back_timer.isActive():
            self.back_timer.start()

    def save_capture(self) -> None:
        """⋯ → 保存识别截图：倒数 capture_delay 秒（显示在小窗底部）再截，留时间切回游戏。"""
        if self.capture_timer.isActive():
            return
        if self.capture_delay <= 0:
            self._save_capture_now()
            return
        self.capture_left = self.capture_delay
        self._show_countdown()
        self.capture_timer.start()

    def _show_countdown(self) -> None:
        self.window.set_notice(f"{self.capture_left} 秒后保存识别截图，请切回游戏画面…")

    def _capture_tick(self) -> None:
        self.capture_left -= 1
        if self.capture_left > 0:
            self._show_countdown()
            return
        self.capture_timer.stop()
        self.window.set_notice(None)
        self._save_capture_now()

    def _save_capture_now(self) -> None:
        try:
            result = save_capture(self.captures, self.worker.watcher, view=self.worker.view)
        except Exception as exc:  # noqa: BLE001 — 拿不到屏幕大小、截图失败、写不了文件
            self.dialogs.info(f"没能保存识别截图：{exc}")
            return
        text = (f"{result.summary}\n\n已保存：\n{result.png}\n\n同名的 .txt 里是游戏窗口的信息和这时读到的文字。"
                "认不出来时把这两个文件发给给你这个程序的人。")
        if not result.found:
            text += "\n截的是整个屏幕，发之前可以先看一眼。"
        if self.dialogs.ask(text, "打开文件夹", "关闭"):
            self._open_url(QUrl.fromLocalFile(str(result.png.parent)).toString())

    # ---- 检查更新 ----
    def check_update(self) -> None:
        if self.checking:
            return
        self.checking = True
        self.window.update_action.setEnabled(False)
        self.window.update_action.setText("正在检查更新…")
        threading.Thread(target=self._check_in_background, name="tft-update", daemon=True).start()

    def _check_in_background(self) -> None:
        try:
            release = self._check_update()
        except update.UpdateError as exc:
            self._update_done.emit(None, str(exc))
        except Exception as exc:  # noqa: BLE001
            self._update_done.emit(None, f"{type(exc).__name__}: {exc}")
        else:
            self._update_done.emit(release, "")

    def _on_update_done(self, release: update.Release | None, error: str) -> None:
        self.checking = False
        self.window.update_action.setEnabled(True)
        self.window.update_action.setText("检查更新…")
        if error:
            if self.dialogs.ask(f"{error}\n\n可以打开下载页看看有没有新版本。", "打开下载页", "关闭", warning=True):
                self._open_url(update.DOWNLOAD_PAGE)
            return
        if release is None:
            self.dialogs.info(f"现在用的是 {__version__}，还没有发布过新版本。")
            return
        if not release.newer_than(__version__):
            self.dialogs.info(f"已经是最新版本（{__version__}）。")
            return
        when = f"，{release.published} 发布" if release.published else ""
        notes = update.notes_text(release.notes)
        text = (f"有新版本 {release.version}{when}（你现在用的是 {__version__}）。\n\n"
                + (notes + "\n\n" if notes else "")
                + "在下载页下载新的 zip，解压到新的文件夹，关掉旧版本以后把旧的文件夹删掉就行；"
                  "选的段位和图标缓存会接着用。")
        if self.dialogs.ask(text, "打开下载页", "以后再说"):
            self._open_url(release.page_url)

    # ---- 卸载 ----
    def uninstall(self) -> None:
        folder = self._app_folder()
        if folder is None:
            self.dialogs.info("从源码运行时没有要卸载的程序文件夹。")
            return
        text = (f"卸载云顶之弈助手？\n\n会删掉这个文件夹里的程序文件：\n{folder}\n"
                "以及桌面、开始菜单里指向它的快捷方式，和存在 %LOCALAPPDATA%\\tft-helper 里的设置、图标缓存、识别截图。\n"
                "不会动英雄联盟的任何文件。")
        if not self.dialogs.ask(text, "卸载", warning=True):
            return
        try:
            self._launch_uninstall(folder)
        except OSError as exc:
            self.dialogs.info(f"卸载程序没能启动：{exc}\n可以双击程序文件夹里的“卸载.bat”。")
            return
        self.shutdown()
        self._quit()

    def shutdown(self) -> None:
        """退出前：停下局内识别的线程（放掉文字识别引擎）、收起游戏上的标签。"""
        if self.worker.running:
            self.worker.stop(timeout=2.0)
        self._hide_badges()
        if self.dev is not None:
            self.dev.close()
