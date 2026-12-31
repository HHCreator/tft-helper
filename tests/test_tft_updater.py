"""小窗里的更新：打开时自己查、上面多一条提示、点一下就更新、进度、取消、出错、交给更新脚本后退出。
联网、下载、更新脚本都换成假的。用 Qt 的 offscreen 模式跑。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading  # noqa: E402
import time  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402

QtWidgets = pytest.importorskip("PySide6.QtWidgets", reason="没有可用的 Qt", exc_type=ImportError)

from github_fake import FakeGitHub  # noqa: E402
from tft_helper import __version__, update  # noqa: E402
from tft_helper.settings import Settings  # noqa: E402
from tft_helper.ui import updater as updater_mod  # noqa: E402
from tft_helper.ui.overlay import Overlay  # noqa: E402
from tft_helper.ui.store import DataStore  # noqa: E402
from tft_helper.ui.updater import Updater  # noqa: E402

NEWER = update.parse_release(FakeGitHub("v99.0.0").release())
SAME = update.parse_release(FakeGitHub(f"v{__version__}").release())


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class FakeDialogs:
    def __init__(self) -> None:
        self.shown: list[str] = []

    def info(self, text: str) -> None:
        self.shown.append(text)

    def ask(self, text: str, yes: str, no: str = "取消", *, warning: bool = False) -> bool:
        self.shown.append(text)
        return True


@pytest.fixture
def setup(qapp, tmp_path, monkeypatch):
    """打包好的程序，GitHub 上有 99.0.0。各个假的东西都能在测试里换。"""
    monkeypatch.setattr(updater_mod, "CHECK_DELAY_MS", 0)
    monkeypatch.setattr(updater_mod, "READY_DELAY_MS", 0)
    monkeypatch.setattr(updater_mod, "CLEANUP_DELAY_S", 0)
    s = SimpleNamespace(latest=NEWER, folder=tmp_path, checks=0, opened=[], launched=[], left=[], dialogs=FakeDialogs(), settings=Settings(None))

    def check():
        s.checks += 1
        if isinstance(s.latest, Exception):
            raise s.latest
        return s.latest

    def prepare(release, folder, *, http, progress, cancelled):
        (folder / "_update" / "new").mkdir(parents=True)
        progress("download", 50, 100)
        return folder / "_update" / "new"

    s.prepare, s.launch = prepare, lambda folder, version: s.launched.append((folder, version))
    s.window = Overlay(DataStore(), settings=s.settings, on_quit=lambda: None)
    s.updater = Updater(s.window, s.dialogs, check=check, app_folder=lambda: s.folder, open_url=s.opened.append, leave=lambda: s.left.append(True),
                        prepare=lambda *a, **k: s.prepare(*a, **k), launch=lambda *a: s.launch(*a))
    s.window.show()

    def until(condition, timeout=5.0):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.005)
        assert condition()

    s.until = until
    yield s
    s.updater.close()
    if s.updater.dialog is not None:
        s.updater.dialog.working = False
        s.updater.dialog.close()
    s.window.close()


def start_and_wait(s) -> None:
    s.updater.start()
    s.until(lambda: s.checks and not s.updater.checking)


def test_a_new_version_shows_up_when_the_window_opens(setup):
    start_and_wait(setup)
    assert setup.window.update_bar.isVisible() and setup.window.update_text.text() == "有新版本 99.0.0"
    assert setup.dialogs.shown == [] and setup.updater.dialog is None and setup.launched == []      # 只提示，什么都没下载


@pytest.mark.parametrize("latest", [SAME, None, update.UpdateError("连不上"), RuntimeError("别的"), update.Release("99.0.0", "v99.0.0", "https://github.com/x")],
                         ids=["已经最新", "没发布过", "查不到", "意外", "还在打包"])
def test_nothing_shows_when_there_is_nothing_to_install(setup, latest):
    setup.latest = latest
    start_and_wait(setup)
    assert not setup.window.update_bar.isVisible() and setup.dialogs.shown == [] and setup.updater.dialog is None


def test_checking_by_itself_can_be_turned_off_and_is_only_for_the_packaged_app(setup, qapp):
    action = setup.window.start_check_action
    assert action.isChecked() and not action.isVisible()
    action.setChecked(False)
    setup.updater.start()
    assert action.isVisible() and setup.settings.get("check_on_start") is False
    action.setChecked(True)
    setup.folder = None                       # 从源码运行
    setup.updater.start()
    for _ in range(20):
        qapp.processEvents()
    assert setup.checks == 0 and not action.isVisible()


def test_one_click_updates_and_leaves(setup, tmp_path):
    start_and_wait(setup)
    setup.window.update_button.click()
    assert setup.updater.dialog.isVisible() and setup.updater.dialog.close_button.text() == "取消"
    setup.until(lambda: setup.left)
    assert setup.launched == [(tmp_path, "99.0.0")]
    assert "几秒后自己打开 99.0.0" in setup.updater.dialog.status.text()
    assert setup.updater.dialog.close()       # 退出时这个窗口要让关
    setup.updater.close()
    assert (tmp_path / "_update" / "new").exists()        # 交给脚本了，退出时不能删


def test_what_changed_and_later(setup):
    start_and_wait(setup)
    setup.window.notes_button.click()
    dialog = setup.updater.dialog
    assert "99.0.0" in dialog.head.text() and __version__ in dialog.head.text()
    text = dialog.notes.toPlainText()
    assert "新功能" in text and "解压" not in text
    dialog.page_button.click()
    assert setup.opened == [NEWER.page_url]
    dialog.close_button.click()
    assert setup.updater.dialog is None and setup.window.update_bar.isVisible() and setup.launched == []
    setup.window.notes_button.click()         # 关了还能再打开
    assert setup.updater.dialog.isVisible()


def test_the_dialog_comes_back_in_front_when_our_window_is_clicked(setup, monkeypatch):
    """前后顺序真不真，在 Windows 上由 test_tft_covered.py 查。"""
    raised = []
    monkeypatch.setattr(updater_mod.UpdateDialog, "raise_", lambda self: raised.append(True))
    start_and_wait(setup)
    setup.window.notes_button.click()
    dialog = setup.updater.dialog
    raised.clear()
    focused = QtWidgets.QApplication.instance().focusWindowChanged
    focused.emit(dialog.windowHandle())
    focused.emit(None)                                # 切到别的程序去了
    QtWidgets.QApplication.processEvents()
    assert raised == []
    focused.emit(setup.window.windowHandle())
    setup.until(lambda: raised)
    dialog.close_button.click()
    raised.clear()
    focused.emit(setup.window.windowHandle())         # 更新窗口关了就不管了
    QtWidgets.QApplication.processEvents()
    assert raised == [] and setup.updater.dialog is None


def ask(setup) -> str:
    """⋯ → 检查更新…，返回对话框里说了什么。"""
    setup.window.update_action.trigger()
    assert setup.window.update_action.text() == "正在检查更新…" and not setup.window.update_action.isEnabled()
    setup.until(lambda: not setup.updater.checking)
    assert setup.window.update_action.text() == "检查更新…" and setup.window.update_action.isEnabled()
    return setup.dialogs.shown.pop() if setup.dialogs.shown else ""


def test_checking_by_hand_always_answers(setup):
    setup.latest = SAME
    assert ask(setup) == f"已经是最新版本（{__version__}）。"
    setup.latest = None
    assert "还没有发布过新版本" in ask(setup)
    setup.latest = update.UpdateError("没查到最新版本（api.github.com：HTTP 500）")
    assert "HTTP 500" in ask(setup) and setup.opened == [update.DOWNLOAD_PAGE]
    setup.latest = NEWER
    assert ask(setup) == "" and setup.updater.dialog.isVisible() and setup.updater.dialog.install_button.isVisible()


def test_asking_while_it_is_checking_by_itself(setup, qapp):
    """打开时自己查到一半，用户点了“检查更新…”：不再查一次，但是要出声。"""
    go = threading.Event()
    setup.updater._check = lambda: go.wait(5) and SAME
    setup.updater.check(quiet=True)
    setup.window.update_action.trigger()
    go.set()
    setup.until(lambda: setup.dialogs.shown)
    assert "已经是最新版本" in setup.dialogs.shown[0]


@pytest.mark.parametrize("latest, folder, why", [(NEWER, False, "git pull"), (update.Release("99.0.0", "v99.0.0", "https://github.com/x"), True, "还没放上去")])
def test_when_it_cannot_update_itself(setup, latest, folder, why):
    setup.latest = latest
    setup.folder = setup.folder if folder else None
    ask(setup)
    dialog = setup.updater.dialog
    assert why in dialog.status.text() and not dialog.install_button.isVisible() and dialog.page_button.isVisible()
    assert not setup.window.update_bar.isVisible()


def test_a_failed_update_changes_nothing_and_can_be_retried(setup):
    start_and_wait(setup)
    works = setup.prepare

    def failing(*args, **kwargs):
        raise update.UpdateError("下载的文件和 GitHub 给的校验值对不上")

    setup.prepare = failing
    setup.window.update_button.click()
    dialog = setup.updater.dialog
    setup.until(lambda: not dialog.working)
    assert "校验值对不上" in dialog.status.text() and "原来的程序没有动" in dialog.status.text() and setup.left == []
    setup.prepare = works
    assert dialog.install_button.text() == "再试一次" and dialog.install_button.isEnabled()
    dialog.install_button.click()
    setup.until(lambda: setup.left)


def slow(setup) -> threading.Event:
    """准备新版本要很久，直到有人取消。返回的事件：后台真的停下来了。"""
    stopped = threading.Event()

    def prepare(release, folder, *, http, progress, cancelled):
        (folder / "_update").mkdir()
        while not cancelled():
            time.sleep(0.005)
        stopped.set()
        raise update.Cancelled()

    setup.prepare = prepare
    return stopped


@pytest.mark.parametrize("how", ["button", "close", "escape"])
def test_cancelling(setup, how):
    start_and_wait(setup)
    slow(setup)
    setup.window.update_button.click()
    dialog = setup.updater.dialog
    {"button": dialog.close_button.click, "close": dialog.close, "escape": dialog.reject}[how]()
    assert dialog.isVisible() and dialog.status.text() == "正在取消…"
    setup.until(lambda: not dialog.working)
    assert "已取消" in dialog.status.text() and dialog.close_button.text() == "关闭"
    dialog.close_button.click()
    assert setup.updater.dialog is None and setup.left == []


def test_quitting_while_downloading_stops_and_cleans_up(setup, tmp_path):
    start_and_wait(setup)
    stopped = slow(setup)
    setup.window.update_button.click()
    setup.until(lambda: (tmp_path / "_update").exists())
    setup.updater.close()
    assert stopped.is_set() and not (tmp_path / "_update").exists() and setup.launched == []


def test_the_script_that_does_not_start(setup, tmp_path):
    def launch(folder, version):
        raise OSError("拒绝访问")

    start_and_wait(setup)
    setup.launch = launch
    setup.window.update_button.click()
    setup.until(lambda: "没能启动更新脚本" in setup.updater.dialog.status.text())
    assert setup.left == [] and not (tmp_path / "_update").exists()


def test_after_updating_it_says_so_and_cleans_up(setup, tmp_path):
    (tmp_path / "_update" / "old").mkdir(parents=True)
    setup.latest = SAME
    setup.updater.start("0.7.0")
    assert f"已从 0.7.0 更新到 {__version__}" in setup.window.status.text()
    setup.until(lambda: not (tmp_path / "_update").exists())
