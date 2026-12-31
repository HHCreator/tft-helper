"""小窗里的更新：打开时查一次有没有新版本，有就在小窗上面多一条提示；点“更新”就下载、换好、重新打开。

- 只有打包的程序会自己查（⋯ → 打开时检查新版本，可以关掉），查不到、没有新版本都不出声；
  从源码运行时只有点“检查更新…”才查，也不能自动更新（用 git pull）。
- 点了“更新”才开始下载（tft_helper/update.py），在更新窗口里看得到进度、可以取消；哪一步出错都不动原来的程序。
  都通过了才交给更新脚本，小窗退出，几秒后新版本自己打开。
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QGuiApplication, QWindow
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton, QTextBrowser, QVBoxLayout, QWidget

from tft_helper import __version__, update
from tft_helper.ui.overlay import Overlay
from tft_helper.ui.theme import GOOD, WARN

CHECK_DELAY_MS = 2000          # 打开以后等一下再查，先让阵容数据下载
PROGRESS_EVERY_S = 0.1         # 下载进度最多这么久报一次
READY_DELAY_MS = 1500          # “准备好了”显示多久再退出，让用户看到发生了什么
UPDATED_NOTICE_MS = 15000      # 更新完打开的新版本，“已更新”显示多久
CLEANUP_DELAY_S = 20           # 更新脚本正在删 _update，过这么久再看一眼有没有删干净


def _mb(value: float) -> str:
    return f"{value / 2**20:.1f}"


class UpdateDialog(QDialog):
    """新版本改了什么 + 更新 / 打开下载页 / 以后再说，点了更新以后是进度。"""

    install_requested = Signal()
    cancel_requested = Signal()
    page_requested = Signal()

    def __init__(self, release: update.Release, *, why_not: str = "", parent: QWidget | None = None) -> None:
        """why_not：为什么不能自动更新（从源码运行、压缩包还没放上去），能更新时是空的。"""
        super().__init__(parent)
        self.release = release
        self.working = False
        self._speed_from: tuple[float, int] | None = None
        self.setWindowTitle("云顶之弈助手 - 更新")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)     # 小窗是置顶的，不加这个会被它盖住
        QGuiApplication.instance().focusWindowChanged.connect(self._stay_in_front)

        layout = QVBoxLayout(self)
        when = f"（{release.published} 发布）" if release.published else ""
        self.head = QLabel(f"有新版本 <b>{release.version}</b>{when}，你现在用的是 {__version__}。")
        layout.addWidget(self.head)
        self.notes = QTextBrowser()
        self.notes.setMarkdown(update.notes_text(release.notes) or "这里看不到改了什么，点“打开下载页”查看。")
        layout.addWidget(self.notes, 1)
        self.status = QLabel(why_not)
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.status.setVisible(bool(why_not))
        layout.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.hide()
        layout.addWidget(self.bar)

        buttons = QHBoxLayout()
        self.install_button = QPushButton("更新")
        self.install_button.setObjectName("update")
        self.install_button.setDefault(True)
        self.install_button.setToolTip("下载新版本，核对校验值、试运行通过后替换程序文件，几秒后自己重新打开")
        self.install_button.setVisible(not why_not)
        self.install_button.clicked.connect(lambda _c=False: self.install_requested.emit())
        self.page_button = QPushButton("打开下载页")
        self.page_button.clicked.connect(lambda _c=False: self.page_requested.emit())
        self.close_button = QPushButton("以后再说")
        self.close_button.clicked.connect(lambda _c=False: self.reject())
        buttons.addStretch(1)
        for button in (self.install_button, self.page_button, self.close_button):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.resize(460, 380)

    def _stay_in_front(self, focused: QWindow | None) -> None:
        """更新时小窗照样能点，点一下它就跑到最前面、盖住进度和“取消”：跟着回到它前面。"""
        parent = self.parentWidget()
        if parent is not None and self.isVisible() and focused is not None and focused == parent.windowHandle():
            QTimer.singleShot(0, self, self.raise_)

    def reject(self) -> None:
        """“以后再说”、Esc、右上角的 ×。正在更新时就是取消，等后台停下来再让关。"""
        if not self.working:
            super().reject()
        elif self.close_button.isEnabled():
            self.close_button.setEnabled(False)
            self._say("正在取消…")
            self.cancel_requested.emit()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.working:
            event.ignore()
            self.reject()
        else:
            super().closeEvent(event)

    # ---- 进度 ----
    def _say(self, text: str, color: str = "") -> None:
        self.status.setText(text)
        self.status.setStyleSheet(f"color:{color}" if color else "")
        self.status.show()

    def start_working(self) -> None:
        self.working = True
        self._speed_from = None
        self.install_button.setEnabled(False)
        self.close_button.setText("取消")
        self.bar.setRange(0, 0)
        self.bar.show()
        self._say("正在准备…")

    def show_progress(self, stage: str, done: int, total: int | None) -> None:
        if not self.close_button.isEnabled():      # 正在取消
            return
        self.bar.setRange(0, 1000 if total else 0)
        if total:
            self.bar.setValue(int(done * 1000 / total))
        if stage == "download":
            now = time.monotonic()
            started, first = self._speed_from = self._speed_from or (now, done)
            speed = f"（每秒 {_mb((done - first) / (now - started))} MB）" if now - started >= 1 else ""
            self._say(f"正在下载 {_mb(done)}" + (f" / {_mb(total)} MB" if total else " MB") + speed + "…")
        else:
            self._say({"extract": "正在解压…", "selftest": "正在试运行新版本（十几秒）…"}.get(stage, "正在准备…"))

    def show_ready(self) -> None:
        self.working = False              # 不然程序退出时这个窗口不让关
        self.bar.setRange(0, 1)
        self.bar.setValue(1)
        self.close_button.setEnabled(False)
        self._say(f"准备好了。小窗马上关掉，几秒后自己打开 {self.release.version}。", GOOD)

    def show_error(self, text: str) -> None:
        """text 是空的：用户自己取消的。"""
        self.working = False
        self.bar.hide()
        self.install_button.setEnabled(True)
        self.install_button.setText("再试一次")
        self.close_button.setText("关闭")
        self.close_button.setEnabled(True)
        if text:
            self._say(f"{text}\n原来的程序没有动，照常能用。", WARN)
        else:
            self._say("已取消，下载的文件删掉了。")


class Updater(QObject):
    """检查、提示、更新的流程。界面在主线程里改，联网和文件操作在后台线程里做，结果用信号送回来。"""

    _checked = Signal(object, str)        # Release | None, 出错时的说明
    _progress = Signal(str, int, object)  # 阶段, 完成数, 总数
    _prepared = Signal(str)               # 空的：准备好了；不然是出错的说明
    _cancelled = Signal()

    def __init__(self, window: Overlay, dialogs, *, check: Callable[[], update.Release | None], app_folder: Callable[[], Path | None],
                 open_url: Callable[[str], None], leave: Callable[[], None],
                 prepare: Callable[..., Path] = update.prepare, launch: Callable[[Path, str], object] = update.launch) -> None:
        """leave：收拾好、退出程序（更新脚本等着换文件）。"""
        super().__init__(window)
        self.window = window
        self.dialogs = dialogs
        self._check, self._app_folder, self._open_url, self._leave = check, app_folder, open_url, leave
        self._prepare, self._launch = prepare, launch
        self.release: update.Release | None = None      # 查到的新版本
        self.dialog: UpdateDialog | None = None
        self.checking = False
        self.quiet = False                # 这次是打开时自己查的：没有新版本、查不到都不出声
        self.worker: threading.Thread | None = None     # 正在下载、准备新版本
        self._stop = threading.Event()

        window.check_update.connect(self.check)
        window.update_now.connect(self.update_now)
        window.update_notes.connect(lambda: self.show_dialog(self.release))
        self._checked.connect(self._on_checked)
        self._progress.connect(self._on_progress)
        self._prepared.connect(self._on_prepared)
        self._cancelled.connect(lambda: self._failed(""))

    # ---- 打开时 ----
    def start(self, updated_from: str | None = None) -> None:
        """程序打开时。updated_from：刚从哪个版本更新过来（由更新脚本打开的）。"""
        folder = self._app_folder()
        if updated_from:
            self.window.set_notice(f"已从 {updated_from} 更新到 {__version__}")
            QTimer.singleShot(UPDATED_NOTICE_MS, self, lambda: self.window.set_notice(None))
            if folder is not None:
                threading.Thread(target=self._clean_later, args=(folder,), name="tft-update-clean", daemon=True).start()
        self.window.start_check_action.setVisible(folder is not None)
        if folder is not None and self.window.start_check_action.isChecked():
            QTimer.singleShot(CHECK_DELAY_MS, self, lambda: self.check(quiet=True))

    def _clean_later(self, folder: Path) -> None:
        if not self._stop.wait(CLEANUP_DELAY_S) and self.worker is None:   # 又点了更新的话，_update 是新的，不能删
            update.clean(folder)

    # ---- 检查 ----
    def check(self, quiet: bool = False) -> None:
        if not quiet:
            self.quiet = False            # 自己查到一半时用户点了：查完要出声
            self.window.set_checking(True)
        if self.checking:
            return
        self.checking, self.quiet = True, quiet
        threading.Thread(target=self._check_in_background, name="tft-update-check", daemon=True).start()

    def _check_in_background(self) -> None:
        try:
            release = self._check()
        except update.UpdateError as exc:
            self._checked.emit(None, str(exc))
        except Exception as exc:  # noqa: BLE001
            self._checked.emit(None, f"{type(exc).__name__}: {exc}")
        else:
            self._checked.emit(release, "")

    def _on_checked(self, release: update.Release | None, error: str) -> None:
        self.checking = False
        self.window.set_checking(False)
        newer = release is not None and release.newer_than(__version__)
        if newer and release.asset is not None and self._app_folder() is not None:
            self.release = release
            self.window.offer_update(release.version)
        if self.quiet:
            return
        if newer:
            self.show_dialog(release)
        elif error:
            if self.dialogs.ask(f"{error}\n\n可以打开下载页看看有没有新版本。", "打开下载页", "关闭", warning=True):
                self._open_url(update.DOWNLOAD_PAGE)
        elif release is None:
            self.dialogs.info(f"现在用的是 {__version__}，还没有发布过新版本。")
        else:
            self.dialogs.info(f"已经是最新版本（{__version__}）。")

    def show_dialog(self, release: update.Release) -> UpdateDialog:
        if self.dialog is None:
            why_not = ""
            if self._app_folder() is None:
                why_not = "现在是从源码运行的，不能自动更新：用 git pull 更新源码，或者到下载页下载打包好的程序。"
            elif release.asset is None:
                why_not = "这个版本的 Windows 压缩包还没放上去（刚发布时要等几分钟），过一会儿再检查。"
            self.dialog = UpdateDialog(release, why_not=why_not, parent=self.window)
            self.dialog.install_requested.connect(self.install)
            self.dialog.cancel_requested.connect(self._stop.set)
            self.dialog.page_requested.connect(lambda: self._open_url(release.page_url))
            self.dialog.finished.connect(self._forget)
            self.release = release
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()
        return self.dialog

    def _forget(self, _result: int) -> None:
        self.dialog.deleteLater()
        self.dialog = None

    # ---- 更新 ----
    def update_now(self) -> None:
        """提示上的“更新”：打开更新窗口，马上开始。"""
        self.show_dialog(self.release)
        self.install()

    def install(self) -> None:
        folder = self._app_folder()
        if self.worker is not None or folder is None:
            return
        self._stop.clear()
        self.dialog.start_working()
        self.worker = threading.Thread(target=self._install_in_background, args=(self.release, folder), name="tft-update", daemon=True)
        self.worker.start()

    def _install_in_background(self, release: update.Release, folder: Path) -> None:
        reported = 0.0

        def progress(stage: str, done: int, total: int | None) -> None:
            nonlocal reported
            now = time.monotonic()
            if done and done != total and now - reported < PROGRESS_EVERY_S:
                return
            reported = now
            self._progress.emit(stage, done, total)

        try:
            with update.http_client() as http:
                self._prepare(release, folder, http=http, progress=progress, cancelled=self._stop.is_set)
        except update.Cancelled:
            self._cancelled.emit()
        except update.UpdateError as exc:
            self._prepared.emit(str(exc))
        except Exception as exc:  # noqa: BLE001
            self._prepared.emit(f"更新没成功（{type(exc).__name__}: {exc}）")
        else:
            self._prepared.emit("")

    def _on_progress(self, stage: str, done: int, total: int | None) -> None:
        if self.dialog is not None:
            self.dialog.show_progress(stage, done, total)

    def _on_prepared(self, error: str) -> None:
        if error:
            self._failed(error)
            return
        if self.dialog is not None:
            self.dialog.show_ready()
        QTimer.singleShot(READY_DELAY_MS, self, self._hand_over)

    def _failed(self, error: str) -> None:
        self.worker = None
        if self.dialog is not None:
            self.dialog.show_error(error)

    def _hand_over(self) -> None:
        folder = self._app_folder()
        try:
            self._launch(folder, self.release.version)
        except OSError as exc:
            update.clean(folder)
            self._failed(f"没能启动更新脚本：{exc}")
            return
        self.worker = None                # 交出去了，退出时不能再删 _update
        self._leave()

    def close(self) -> None:
        """退出程序时：正在下载就停下来，把下载的删掉（准备好了还没交给脚本的也不更新了）。"""
        self._stop.set()
        if self.worker is not None:
            self.worker.join(5.0)
            self.worker = None
            update.clean(self._app_folder())
