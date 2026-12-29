"""⋯ 菜单和它背后的事：局内海克斯、装备评级（后台线程、游戏上的标签、“海克斯”页和装备榜）、保存识别截图、
检查更新、卸载、开发者功能的开关。对话框、联网、卸载脚本都换成假的。

用 Qt 的 offscreen 模式跑。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading  # noqa: E402
import time  # noqa: E402
from dataclasses import replace  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

QtWidgets = pytest.importorskip("PySide6.QtWidgets", reason="没有可用的 Qt", exc_type=ImportError)

from tft_fake import HYDRA, fake, snap  # noqa: E402,F401  （fake、snap 是 fixture）
from tft_helper import __version__, update  # noqa: E402
from tft_helper.data.models import Augment  # noqa: E402
from tft_helper.settings import Settings  # noqa: E402
from tft_helper.ui import controller as controller_mod  # noqa: E402
from tft_helper.ui.badges import LABEL_H, LABEL_W, AugmentBadges, ItemBadges, label_rects, label_text  # noqa: E402
from tft_helper.ui.controller import Controller  # noqa: E402
from tft_helper.ui.icons import IconCache  # noqa: E402
from tft_helper.ui.live import AugmentWorker  # noqa: E402
from tft_helper.ui.overlay import Overlay  # noqa: E402
from tft_helper.ui.store import DataStore  # noqa: E402
from tft_helper.vision.items import ItemPick, SeenItem  # noqa: E402
from tft_helper.vision.screen import Rect  # noqa: E402
from tft_helper.vision.titles import title_rect  # noqa: E402
from tft_helper.vision.watcher import AugmentView, CaptureResult, SeenCard  # noqa: E402

LOTUS = Augment("DA_Lotus", "珠光莲花", "Gold", "暴击", "A")
CHEAT = Augment("DA_Cheat", "作弊码", "Silver", "刷新", "S")
NEW = Augment("DA_New", "新海克斯", "Prismatic", "", "")
GAME = Rect(0, 0, 1920, 1080)


def seen_view(missing: bool = False) -> AugmentView:
    cards = (
        SeenCard(LOTUS, Rect(494, 553, 120, 26), 1.0, "珠光莲花"),
        SeenCard(CHEAT, Rect(900, 553, 120, 26), 1.0, "作弊码"),
    )
    if missing:
        return AugmentView(game=GAME, cards=cards, missing=(Rect(1245, 553, 240, 26),))
    return AugmentView(game=GAME, cards=cards + (SeenCard(NEW, Rect(1306, 553, 120, 26), 0.8, "新海克斯"),))


def picking(snap, view: AugmentView | None = None) -> AugmentView:
    """正在选神器：三张里认出两件。view 是同时还开着的海克斯三选一。"""
    rooms = [Rect(960 + 241 * i - 99, 1004, 198, 49) for i in (-1, 0, 1)]
    items = (SeenItem(snap.items["DA_Artifact_MogulsMail"], rooms[0], 1.0, "大亨之铠"),
             SeenItem(snap.items[HYDRA], rooms[1], 0.8, "巨型九头"))
    return replace(view or AugmentView(game=GAME, note="对局中"), pick=ItemPick(items, (rooms[2],)))


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class FakeDialogs:
    def __init__(self, answer: bool = True) -> None:
        self.answer = answer
        self.shown: list[tuple[str, str]] = []

    def info(self, text: str) -> None:
        self.shown.append(("info", text))

    def ask(self, text: str, yes: str, no: str = "取消", *, warning: bool = False) -> bool:
        self.shown.append((yes, text))
        return self.answer


class FakeWorker(AugmentWorker):
    """不开线程：start / stop 只记下来。"""

    def __init__(self) -> None:
        super().__init__()
        self.started = 0
        self.stopped = 0
        self._running = False

    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> None:
        self.started += 1
        self._running = True

    def stop(self, timeout: float = 3.0) -> None:
        self.stopped += 1
        self._running = False
        self.view = AugmentView()
        self.changed.emit(self.view)


class FakeDev:
    def __init__(self) -> None:
        self.calls: list[object] = []

    def set_enabled(self, on: bool) -> None:
        self.calls.append(on)

    def close(self) -> None:
        self.calls.append("close")


@pytest.fixture
def setup(qapp, fake, snap, tmp_path):
    store = DataStore(client_factory=fake.client)
    settings = Settings(tmp_path / "settings.json")
    window = Overlay(store, on_quit=lambda: None, settings=settings)
    worker = FakeWorker()
    badges = AugmentBadges()
    item_badges = ItemBadges(store, IconCache())
    dialogs = FakeDialogs()
    opened: list[str] = []
    launched: list[Path] = []
    quits: list[bool] = []
    folder = {"value": None}
    checks = {"result": None, "error": None}

    def check():
        if checks["error"]:
            raise update.UpdateError(checks["error"])
        return checks["result"]

    c = Controller(window, worker=worker, badges=badges, item_badges=item_badges, dialogs=dialogs, check_update=check,
                   app_folder=lambda: folder["value"], launch_uninstall=launched.append, open_url=opened.append,
                   captures=tmp_path / "captures", quit=lambda: quits.append(True))
    store.loaded.emit(snap)
    window.show()
    qapp.processEvents()
    yield type("Setup", (), dict(window=window, worker=worker, badges=badges, item_badges=item_badges, store=store,
                                 dialogs=dialogs, opened=opened, launched=launched, quits=quits, folder=folder,
                                 checks=checks, controller=c, settings=settings, tmp=tmp_path))
    badges.close()
    item_badges.close()
    window.close()


def wait_until(qapp, condition, timeout=5.0):
    deadline = time.time() + timeout
    while not condition() and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    return condition()


def test_menu_has_the_expected_items(setup):
    w = setup.window
    texts = [a.text() for a in w.menu.actions() if a.isVisible() and not a.isSeparator()]
    assert texts == ["局内显示海克斯、装备评级", "挡住海克斯时自动让开", "保存识别截图（5 秒后截）", "检查更新…", "打开下载页", f"云顶之弈助手 {__version__}"]
    assert w.badges_action.isChecked()       # 默认开着
    w.show_menu()
    assert w.menu.isVisible()
    w.menu.hide()


GAME = Rect(0, 0, 1920, 1080)


def blocked_view(**more) -> AugmentView:
    return AugmentView(game=GAME, blocked=True, **more)


def test_window_steps_aside_while_it_hides_a_card_and_comes_back(setup, qapp):
    w, emit, back = setup.window, setup.worker.changed.emit, setup.controller.back_timer
    assert setup.worker.window == int(w.winId())           # 后台线程要知道小窗在哪
    w.move(900, 80)
    size, at = w.size(), w.pos()
    emit(blocked_view())
    assert w.chip.isVisibleTo(w) and "自动展开" in w.chip.text() and w.pos() == at
    emit(seen_view())                                      # 让开以后三张都认出来了
    assert not back.isActive() and setup.badges.isVisible() and w.chip.isVisibleTo(w)
    emit(AugmentView(game=GAME))                           # 选完了：过一会儿再展开，免得来回闪
    assert back.isActive() and w.chip.isVisibleTo(w)
    back.setInterval(0)
    back.start()
    assert wait_until(qapp, lambda: w.panel.isVisibleTo(w))
    assert w.size() == size and w.pos() == at and "自动展开" not in w.chip.text()


def test_chip_moves_below_the_name_it_would_still_hide(setup):
    w = setup.window
    w.move(930, 535)                                       # 小窗的左上角正好在中间那张的名字上
    setup.worker.changed.emit(blocked_view())
    assert w.y() > title_rect(0, GAME).top + title_rect(0, GAME).height and w.x() == 930
    w.step_back()
    assert (w.x(), w.y()) == (930, 535) and w.panel.isVisibleTo(w)


def test_window_stays_when_the_user_opens_it_again_or_turned_it_off(setup):
    w, emit = setup.window, setup.worker.changed.emit
    emit(blocked_view())
    w.expand()                                             # 用户自己点开了：这一次三选一不再让
    emit(blocked_view(note="还挡着"))
    assert w.panel.isVisibleTo(w)
    w.step_back()                                          # 选完了，下一次照常让
    emit(blocked_view())
    assert w.chip.isVisibleTo(w)
    w.step_back()
    w.aside_action.setChecked(False)
    assert setup.settings.get("step_aside") is False
    emit(blocked_view(note="又挡着"))
    assert w.panel.isVisibleTo(w)
    w.collapse()                                           # 本来就是用户自己缩小的，选完也不展开
    emit(blocked_view())
    w.step_back()
    assert w.chip.isVisibleTo(w)


def test_new_snapshot_feeds_the_name_index(setup, snap):
    assert setup.worker.index is not None and len(setup.worker.index) > 0
    some = next(a for a in snap.augments.values() if a.tier)
    assert setup.worker.index.match(some.name).augment.id == some.id
    # 装备的名字中文、英文都认
    assert setup.worker.items.match("巨型九头蛇").item.id == setup.worker.items.match("Titanic Hydra").item.id == HYDRA


def test_recognized_augments_show_on_the_game_and_the_page(setup, qapp):
    c = setup.controller
    c.start()
    assert setup.worker.started == 1
    setup.worker.changed.emit(seen_view())
    qapp.processEvents()
    page = setup.window.augments_page
    assert not page.live.isHidden()
    text = page.live.text()
    assert "刚认出的海克斯" in text and "珠光莲花" in text and "作弊码" in text and "未上榜" in text
    assert "胜率" not in text and "名次" not in text
    assert setup.window.tab_buttons[2].text() == "海克斯 ●"
    assert setup.badges.isVisible() and len(setup.badges._labels) == 3
    # 卡片消失：标签收起来，页面上换成状态
    setup.worker.changed.emit(AugmentView(game=GAME, note="对局中：海克斯三选一出现时会自动认出来"))
    qapp.processEvents()
    assert not setup.badges.isVisible()
    assert "海克斯三选一出现时会自动认出来" in page.live.text()
    assert setup.window.tab_buttons[2].text() == "海克斯"


def test_recognized_items_show_on_the_game_and_the_page(setup, snap, qapp):
    window, tiers = setup.window, setup.window.item_tiers
    setup.controller.start()
    setup.worker.changed.emit(picking(snap))
    assert setup.item_badges.isVisible() and not setup.badges.isVisible()
    assert len(setup.item_badges._labels) == 2 and len(setup.item_badges._gaps) == 1
    assert window.tab_buttons[1].text() == "装备 ●" and window.tab_buttons[2].text() == "海克斯"
    assert not tiers.live.isHidden() and window.items_tab.buttons[1].text() == "装备榜 ●"
    text = tiers.text()
    assert "刚认出的装备" in text and "大亨之铠" in text and "巨型九头蛇" in text and "还有 1 件没认出来" in text
    assert "胜率" not in text and "名次" not in text.replace("名次提升", "")
    assert wait_until(qapp, lambda: setup.store.fits(HYDRA) is not None)   # 适配英雄自动下载
    # 选了给装备的海克斯：海克斯卡还没退完，选装备的面板就出来了，两边都显示
    setup.worker.changed.emit(picking(snap, seen_view()))
    assert setup.item_badges.isVisible() and setup.badges.isVisible()
    assert window.tab_buttons[1].text() == "装备 ●" and window.tab_buttons[2].text() == "海克斯 ●"
    # 选完：都收起来
    setup.worker.changed.emit(AugmentView(game=GAME, note="对局中"))
    assert not setup.item_badges.isVisible() and not setup.badges.isVisible()
    assert tiers.live.isHidden() and window.tab_buttons[1].text() == "装备" and window.items_tab.buttons[1].text() == "装备榜"


def test_turning_badges_off_stops_watching_and_is_remembered(setup, snap, qapp):
    setup.controller.start()
    setup.worker.changed.emit(picking(snap, seen_view()))
    qapp.processEvents()
    assert setup.badges.isVisible() and setup.item_badges.isVisible()
    setup.window.badges_action.setChecked(False)
    qapp.processEvents()
    assert setup.worker.stopped == 1 and not setup.badges.isVisible() and not setup.item_badges.isVisible()
    assert setup.window.augments_page.live.isHidden() and setup.window.item_tiers.live.isHidden()
    assert setup.window.tab_buttons[1].text() == "装备"
    assert not setup.window.capture_action.isEnabled()
    assert Settings(setup.tmp / "settings.json").get("augment_badges") is False
    setup.window.badges_action.setChecked(True)
    assert setup.worker.started == 2 and setup.window.capture_action.isEnabled()


def test_badges_off_at_startup_means_no_watching(qapp, snap, tmp_path):
    settings = Settings(tmp_path / "settings.json")
    settings.set("augment_badges", False)
    window = Overlay(DataStore(), on_quit=lambda: None, settings=settings)
    worker = FakeWorker()
    c = Controller(window, worker=worker, badges=AugmentBadges(), dialogs=FakeDialogs(), app_folder=lambda: None)
    c.start()
    assert worker.started == 0 and not window.badges_action.isChecked()
    window.close()


def test_badge_positions_sit_above_each_title():
    view = seen_view(missing=True)
    labels, gaps = label_rects(view, 1.0)
    assert len(labels) == 2 and len(gaps) == 1
    assert labels[0].width() == LABEL_W and labels[0].height() == LABEL_H
    assert labels[0].center().x() == pytest.approx(494 + 60)
    assert labels[0].bottom() < 553           # 在标题上面
    assert gaps[0].center().x() == pytest.approx(1245 + 120)
    # 屏幕缩放 150%：逻辑坐标除以 1.5
    scaled, _ = label_rects(view, 1.5)
    assert scaled[0].center().x() == pytest.approx((494 + 60) / 1.5)


def test_badge_shows_kind_and_as_many_details_as_fit(qapp):
    aug = replace(LOTUS, kinds=("经济",), details=("大量经济", "要连败", "持续经济", "给刷新"))
    text, width = label_text(aug, 1000)
    assert text == "大量经济 · 要连败 · 持续经济" and width > LABEL_W        # 最多三个
    short, narrow = label_text(aug, width - 1)
    assert short == "大量经济 · 要连败" and narrow < width
    assert label_text(aug, 0)[0] == ""                                       # 再窄也有强度档和主类
    assert label_text(replace(aug, tier=""), 1000)[0].startswith("未上榜 · 大量经济")
    assert label_text(NEW, 1000) == ("未上榜", LABEL_W) and label_text(LOTUS, 1000) == ("强度档", LABEL_W)
    # 三张都写满也不会挨到一起
    view = seen_view()
    view = replace(view, cards=tuple(replace(c, augment=aug) for c in view.cards))
    for dpr in (1.0, 1.5, 2.0):
        labels, _ = label_rects(view, dpr)
        assert all(a.right() < b.left() for a, b in zip(labels, labels[1:]))


def test_badges_window_paints(setup, qapp):
    setup.badges.show_view(seen_view(missing=True))
    qapp.processEvents()
    image = setup.badges.grab().toImage()
    assert not image.isNull() and image.width() >= 2 * LABEL_W
    setup.badges.show_view(None)
    assert not setup.badges.isVisible()


def test_save_capture_counts_down_then_reports_what_it_saved(setup, monkeypatch):
    saved = setup.tmp / "captures" / "tft-1.png"
    calls = []

    def fake_save(folder, watcher, view=None):
        calls.append((folder, view))
        return CaptureResult(saved, found=True, blank=False)

    monkeypatch.setattr(controller_mod, "save_capture", fake_save)
    c, window = setup.controller, setup.window
    window._set_status("数据已更新")
    window.capture_action.trigger()
    # 先倒数 5 秒（留时间切回游戏），倒计时显示在小窗底部
    assert c.capture_timer.isActive() and not calls
    assert "5 秒后保存识别截图" in window.status.text()
    window._set_status("别的状态")             # 倒数时数据更新了：倒计时还显示着
    assert "秒后保存识别截图" in window.status.text()
    window.capture_action.trigger()             # 倒数时再点一次：不重新开始
    for _ in range(4):
        c._capture_tick()
    assert "1 秒后保存识别截图" in window.status.text() and not calls
    c._capture_tick()
    assert not c.capture_timer.isActive() and calls == [(setup.tmp / "captures", setup.worker.view)]
    assert window.status.text() == "别的状态"
    kind, text = setup.dialogs.shown[-1]
    assert kind == "打开文件夹" and str(saved) in text and "截到了游戏画面" in text
    assert setup.opened and setup.opened[-1].startswith("file:")

    # 没找到游戏窗口：存的是整个屏幕，提醒发之前先看一眼
    c.capture_delay = 0
    monkeypatch.setattr(controller_mod, "save_capture",
                        lambda folder, watcher, view=None: CaptureResult(saved, found=False, blank=False))
    window.capture_action.trigger()
    text = setup.dialogs.shown[-1][1]
    assert "没找到云顶之弈的游戏窗口" in text and "先看一眼" in text

    def broken(folder, watcher, view=None):
        raise RuntimeError("拿不到屏幕的大小")

    monkeypatch.setattr(controller_mod, "save_capture", broken)
    window.capture_action.trigger()
    assert setup.dialogs.shown[-1] == ("info", "没能保存识别截图：拿不到屏幕的大小")


def run_check(setup, qapp):
    count = len(setup.dialogs.shown)
    setup.window.update_action.trigger()
    assert wait_until(qapp, lambda: len(setup.dialogs.shown) > count)
    assert setup.window.update_action.isEnabled() and setup.window.update_action.text() == "检查更新…"
    return setup.dialogs.shown[-1]


def test_check_update_paths(setup, qapp):
    setup.checks["result"] = update.Release("99.0", "v99.0", "https://github.com/HHCreator/tft-helper/releases/tag/v99.0",
                                            notes="## 新版本\n- 更好用", published="2027-01-01")
    kind, text = run_check(setup, qapp)
    assert kind == "打开下载页" and "有新版本 99.0，2027-01-01 发布" in text and "更好用" in text
    assert setup.opened[-1] == "https://github.com/HHCreator/tft-helper/releases/tag/v99.0"

    setup.checks["result"] = update.Release(__version__, f"v{__version__}", "https://github.com/x")
    assert run_check(setup, qapp) == ("info", f"已经是最新版本（{__version__}）。")

    setup.checks["result"] = None
    assert "还没有发布过新版本" in run_check(setup, qapp)[1]

    setup.checks["error"] = "没查到最新版本（api.github.com：HTTP 500）"
    kind, text = run_check(setup, qapp)
    assert kind == "打开下载页" and "HTTP 500" in text
    assert setup.opened[-1] == update.DOWNLOAD_PAGE


def test_download_page(setup):
    setup.window.download_action.trigger()
    assert setup.opened == [update.DOWNLOAD_PAGE]


def test_uninstall_only_in_the_packaged_app(setup, qapp, tmp_path):
    assert not setup.window.uninstall_action.isVisible()
    setup.controller.uninstall()
    assert setup.dialogs.shown[-1] == ("info", "从源码运行时没有要卸载的程序文件夹。")

    folder = tmp_path / "TftHelper"
    setup.folder["value"] = folder
    setup.dialogs.answer = False
    setup.controller.uninstall()
    assert setup.launched == [] and setup.quits == []
    setup.dialogs.answer = True
    setup.controller.start()
    setup.controller.uninstall()
    assert setup.launched == [folder] and setup.quits == [True]
    assert setup.worker.stopped == 1        # 退出前停下识别


def test_uninstall_menu_item_in_the_packaged_app(qapp, tmp_path):
    window = Overlay(DataStore(), on_quit=lambda: None)
    Controller(window, worker=FakeWorker(), badges=AugmentBadges(), dialogs=FakeDialogs(),
               app_folder=lambda: tmp_path)
    assert window.uninstall_action.isVisible()
    window.close()


def test_dev_features_only_when_given(qapp):
    window = Overlay(DataStore(), on_quit=lambda: None)
    assert not window.dev_action.isVisible()
    dev = FakeDev()
    c = Controller(window, worker=FakeWorker(), badges=AugmentBadges(), dialogs=FakeDialogs(),
                   app_folder=lambda: None, dev=dev)
    assert window.dev_action.isVisible()
    window.dev_action.setChecked(True)
    window.dev_action.setChecked(False)
    c.shutdown()
    assert dev.calls == [True, False, "close"]
    window.close()


def test_real_worker_thread_starts_polls_and_stops(qapp):
    polls = threading.Event()

    class Watcher:
        def __init__(self, index, *, items, cover):
            self.index = index
            self.items = items
            self.closed = False
            self.count = 0

        def poll(self):
            self.count += 1
            polls.set()
            return seen_view() if self.count >= 2 else AugmentView(note="找游戏")

        def close(self):
            self.closed = True

    worker = AugmentWorker(make_watcher=Watcher)
    views = []
    worker.changed.connect(views.append)
    worker.start()
    assert polls.wait(5)
    assert wait_until(qapp, lambda: any(v.visible for v in views))
    watcher = worker.watcher
    worker.stop()
    assert not worker.running and watcher.closed
    assert views[-1] == AugmentView()          # 停下时收起标签


def test_worker_survives_errors_in_poll(qapp):
    class Broken:
        def __init__(self, index, *, items, cover):
            pass

        def poll(self):
            raise ValueError("坏了")

        def close(self):
            pass

    worker = AugmentWorker(make_watcher=Broken)
    views = []
    worker.changed.connect(views.append)
    worker.start()
    assert wait_until(qapp, lambda: bool(views))
    worker.stop()
    assert views[0].note == "识别出错：ValueError: 坏了"
