"""小窗的“实时”页、⋯ 菜单里的开关、放录像（开发者功能，dev/live_page.py、dev/replay.py）。局面是编的，不看屏幕。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import time  # noqa: E402
from dataclasses import replace  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402

QtWidgets = pytest.importorskip("PySide6.QtWidgets", reason="没有可用的 Qt", exc_type=ImportError)

from test_vod_digest import played  # noqa: E402
from test_vod_game import Log, bench  # noqa: E402
from tft_fake import DRAVEN, THRESH, FakeMetaTft, details, planner, snap  # noqa: E402,F401
from tft_helper.data.pairs import Pairs  # noqa: E402
from tft_helper.dev import wording  # noqa: E402
from tft_helper.dev.coach import Coach  # noqa: E402
from tft_helper.dev.collab import Met  # noqa: E402
from tft_helper.dev.features import DevFeatures  # noqa: E402
from tft_helper.dev.live_page import GUESTS, SETTING, LiveFeature, LivePage, LiveWorker  # noqa: E402
from tft_helper.dev.replay import Replay  # noqa: E402
from tft_helper.dev.routes_page import RoutesPage  # noqa: E402
from tft_helper.dev.shop import ShopView  # noqa: E402
from tft_helper.dev.tips import Tip  # noqa: E402
from tft_helper.dev.watch import NOTE_WATCHING, LiveView  # noqa: E402
from tft_helper.settings import Settings  # noqa: E402
from tft_helper.ui.icons import IconCache  # noqa: E402
from tft_helper.ui.overlay import Overlay  # noqa: E402
from tft_helper.ui.store import DataStore  # noqa: E402
from tft_helper.vod.store import save_readings  # noqa: E402
from vod_fake import table, trait_panel, unit, units, zh  # noqa: E402,F401


PAIRS = Pairs()               # 随后取好的搭配数据，这里只看换没换上


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def at(planner, log: Log, t: float) -> LiveView:  # noqa: F811
    """第 t 秒时小窗要显示的。"""
    coach = Coach(planner)
    for r in log.rows:
        if r.t <= t:
            coach.feed(r)
    return LiveView(coach.look(t), NOTE_WATCHING, planner=planner)


@pytest.fixture(scope="module")
def game(zh, table):  # noqa: F811
    """从 2-1 看起的一局：连赢，3-1 打完野怪，3-3 要选秀，商店里来了锤石。"""
    log = Log(zh, table)(0, bar=True, stage="2-1", level=4, health=[100, 1]).shop(1, "Nasus KSante Jhin Ashe Olaf", 20)
    log.board(3, "Nasus KSante Galio")(5, items=bench("BFSword SparringGloves"))
    for i, stage in enumerate(("2-2", "2-3", "2-5", "2-6", "2-7", "3-1", "3-2", "3-3", "3-5"), 1):
        log(40 * i, stage=stage, health=[100, 1], gold=30 + i, level=4 + (i > 3) + (i > 6)).board(40 * i + 4, "Nasus KSante Galio Olaf")
        log(40 * i + 30, team=[["DA_Nasus19", 2], ["DA_Galio19", 1]])(40 * i + 30.2, gold=31 + i)
    log.shop(325, "Thresh KSante Jhin Ashe Olaf", 38)
    return log


def test_the_page_shows_where_we_are_and_the_routes(qapp, planner, game):  # noqa: F811
    page = LivePage(IconCache())
    page.set_view(at(planner, game, 330))
    text = page.text()
    assert "<b>3-3</b>" in text and "6 级" in text and "38 块" in text and "血 100" in text and NOTE_WATCHING in text
    assert "首选" in text and "古典乐 锤石" in text and len(page.cards) == text.count("备选") + 1 >= 2      # 这份小数据里只有两条还来得及
    assert [t.tip.kind for t in page.tips][:1] == ["买"] and "锤石（4 费）：" in page.tips[0].label.text()
    assert any(t.tip.kind == "选秀" for t in page.tips)
    assert page.weighing.isHidden() and page.lost.isHidden()
    page.set_view(replace(page.live, lost=("血量",)))
    assert "小窗盖住了血量，看不到" in page.text()


def test_after_creeps_the_routes_are_compared_side_by_side(qapp, planner, game):  # noqa: F811
    page = LivePage(IconCache())
    page.set_view(at(planner, game, 260))
    assert page.live.view.now.stage == "3-1"
    text = page.weighing.text()
    assert all(word in text for word in ("装备", "留得下", "主 C", "最晚转")) and "&lt;" not in text
    assert text.count("<tr>") >= 5 and "/4" in text                       # 场上四个，留得下几个


def test_what_to_do_this_round(qapp, planner, game):  # noqa: F811
    """升不升级、搜不搜牌、场上换谁，排在别的提醒前面；场上的临时主 C、主坦写在局面下面。"""
    page = LivePage(IconCache())
    page.set_view(at(planner, game, 330))
    kinds = [row.tip.kind for row in page.plans]
    assert "升级" in kinds and ({"搜牌", "攒钱"} & set(kinds)) and page.text().index("升级") < page.text().index(page.tips[0].tip.text[:4])
    assert "场上临时主坦 内瑟斯" in page.now.text() and "主 C" not in page.now.text()                  # 这一局场上全是前排
    assert "海克斯要给经验" in page.cards[0].augments.text() and page.choice.isHidden() and page.crowd.isHidden()


def test_the_best_board_from_the_hand(qapp, planner, game, zh, table):  # noqa: F811
    """不套哪个阵容：手里最能打的一套画成一行头像，现在不在场上的点个绿点；换好了就不画了。"""
    log = Log(zh, table)(0, bar=True, stage="3-5", level=4, health=[80, 3]).board(3, "Nasus Olaf Taric Ashe")
    log.shop(4, "Jhin Mel Galio KSante Sett", 60).shop(5, "- Mel Galio KSante Sett", 56).shop(6, "- - Galio KSante Sett", 52)
    page = LivePage(IconCache())
    page.set_view(at(planner, log, 20))
    row, stand = next(row for row in page.plans if row.tip.kind == "现组"), page.live.view.stand
    assert stand.swap and row.team.units == stand.units and row.team.marked == set(stand.units) - set(page.live.view.now.board) != set()
    assert "手里最能打的一套" in page.text() and row.grab().toImage().width() > 0
    log.board(30, " ".join(u.split("_")[1][:-2] for u in stand.units))
    page.set_view(at(planner, log, 40))
    assert "场上这套已经是手里最能打的" in page.text() and not any(hasattr(row, "team") for row in page.plans)


def test_which_augment_to_take(qapp, planner, game):  # noqa: F811
    """正在三选一：每张一行，说合哪条路；选哪张打星。选完就收起来。"""
    log = Log(game.snap, game.table)
    log.rows = [r for r in game.rows if r.t < 280]
    log(285, bar=False, choice={"kind": "augment", "cards": ["DA_ClearMind", "DA_RollingForDays", "DA_CalculatedLoss"]})(300, choice=None)(301, bar=True)
    page = LivePage(IconCache())
    page.set_view(at(planner, log, 290))
    text = page.text()
    assert text.count("★") == 1 and "清晰头脑" in text and "给经验，合打到后期的" in text and "还能换的先换一张看看" in text
    assert wording.about(page.live.view) != wording.about(at(planner, log, 305).view)
    page.set_view(at(planner, log, 305))
    assert page.choice.isHidden() and "★" not in page.text()


def test_which_item_to_take(qapp, planner, game):  # noqa: F811
    """锻造器几选一：和选海克斯一样写，没有“先换一张看看”。"""
    log = Log(game.snap, game.table)
    log.rows = [r for r in game.rows if r.t < 280]
    log(285, bar=False, choice={"kind": "item", "cards": ["DA_InfinityEdge", "DA_RedBuff", "DA_GargoyleStoneplate"]})(300, choice=None)(301, bar=True)
    page = LivePage(IconCache())
    page.set_view(at(planner, log, 290))
    text = page.choice.text()
    assert text.count("★") == 1 and text.startswith("<span") and ">装备</span>" in text and "首选的 " in text and "还能换" not in text
    page.set_view(at(planner, log, 305))
    assert page.choice.isHidden()


def test_who_else_is_on_the_same_cards(qapp, planner, game, zh, table):  # noqa: F811
    """看过别人的棋盘：写首选的主 C、主坦几家在用，卡片上被抢的牌也写。这一局手里还没几张，锤石有人用了，首选就让给德莱文。"""
    log = Log(zh, table)
    log.rows, page = list(game.rows), LivePage(IconCache())
    page.set_view(at(planner, log, 330))
    assert "家在抢）" not in page.text()                                                               # 没看过别人：不猜
    panel = trait_panel(units("Thresh Jhin Mel Nasus KSante Galio Samira"), zh, table)
    log(331, foe={"who": 0, "rows": [[r.trait, r.count, r.active] for r in panel.rows], "hidden": panel.hidden, "missing": 0})
    page.set_view(at(planner, log, 335))
    first, second = page.cards[:2]
    assert [r.comp.id for r in page.live.view.routes[:2]] == [DRAVEN, THRESH] and "看过 1 家，德莱文 没人用" in page.crowd.text()
    assert second.keys.text().count("家在抢）") >= 2 and "家在抢）" not in first.keys.text()


def test_what_else_it_suggests(qapp, planner, game):  # noqa: F811
    """另外推荐的开史密奇、吃合奏排在别的提醒后面。要的人多的画成一行头像，手里没有的点个绿点。"""
    page, live = LivePage(IconCache()), at(planner, game, 330)
    page.set_view(live)
    assert page.guests == []
    team = units("Nasus Galio Mel Senna")
    rows = (Tip("合奏", "加里奥 先别卖，再来 2 个就能开", units("Galio")), Tip("史密奇", "到 9 级上这 4 个 <都行>", team), Tip("没见过的", "……", team))
    page.set_view(replace(live, view=replace(live.view, guests=rows)))
    text = page.text()
    assert [r.tip for r in page.guests] == [*rows] and text.index(page.tips[-1].tip.text[:4]) < text.index("加里奥 先别卖") < text.index("&lt;都行&gt;")
    assert not hasattr(page.guests[0], "team") and page.guests[1].team.units == team and page.guests[1].team.marked == set(units("Mel Senna"))
    same = list(page.guests)
    page.set_view(replace(page.live, note="别的变了"))
    assert all(a is b for a, b in zip(same, page.guests, strict=True))
    page.set_view(live)
    assert page.guests == []


def test_unlocked_heroes_are_not_nagged_about(qapp, planner, details, zh, table):  # noqa: F811
    """要解锁的英雄在商店里来过了，卡片上就不再写“要先解锁”。"""
    page, log = LivePage(IconCache()), Log(zh, table)(0, bar=True, stage="3-5", level=6).board(3, "Mel Jhin Galio KSante").shop(4, "Mel Jhin Olaf Taric Sett", 30)
    page.set_view(at(planner, log, 20))
    assert unit("Thresh") in planner.locked(planner.snap.comp(THRESH)) and "锤石 要先解锁" in page.text()
    page.set_view(at(planner, log.shop(25, "Thresh Jhin Olaf Taric Sett", 28), 40))
    assert "古典乐 锤石" in page.text() and "锤石 要先解锁" not in page.text()


def test_nothing_is_redrawn_when_nothing_changed(qapp, planner, game):  # noqa: F811
    """一秒看好几眼：没变的卡片不重画，不然滚动、鼠标停着看的说明都会断。"""
    page = LivePage(IconCache())
    page.set_view(at(planner, game, 330))
    cards, tips = list(page.cards), list(page.tips)
    page.set_view(replace(at(planner, game, 331), note="游戏不在前台，暂停识别"))
    assert all(a is b for a, b in zip(cards, page.cards)) and all(a is b for a, b in zip(tips, page.tips))
    assert "游戏不在前台" in page.text()
    page.set_view(at(planner, game, 100))
    assert page.cards and page.cards[0] is not cards[0]


def test_before_and_after_a_game(qapp, planner):  # noqa: F811
    page = LivePage(IconCache())
    assert "进了对局会自己开始看" in page.text() and not page.cards
    page.set_view(LiveView(note="没在对局里", after=("第 2 名，最后走的是 古典乐 锤石", "这几个回合它列在哪：3-2 首选"), planner=planner))
    assert "第 2 名" in page.text() and "3-2 首选" in page.text() and "进了对局" not in page.text()


# ---- 开关、标签上的圆点、放录像 ----------------------------------------------------


class FakeWatcher:
    """想让它看到什么就看到什么。"""

    def __init__(self, planner, met=None, covers=None, journal=None) -> None:  # noqa: F811
        self.journal, self.met, self.closed, self.views = journal, met, False, [LiveView(note="没找到")]

    def poll(self) -> LiveView:
        return replace(self.views[-1], next_poll=0.02)

    def close(self) -> None:
        self.closed = True


def wait(qapp, ready, seconds: float = 5.0) -> bool:
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        qapp.processEvents()
        if ready():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def window(qapp, tmp_path):
    fake = FakeMetaTft()
    overlay = Overlay(DataStore(client_factory=fake.client), icons=IconCache(), settings=Settings(tmp_path / "settings.json"), on_quit=lambda: None)
    yield overlay
    overlay.close()


@pytest.fixture
def feature(window, planner, snap, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("TFT_HELPER_HOME", str(tmp_path))
    routes = RoutesPage(window.items_page, window.icons, load=lambda client, snap, progress=None: (planner, ""), renew=lambda planner: planner.paired(PAIRS))
    window.store.loaded.connect(routes.set_snapshot)
    shop = SimpleNamespace(worker=SimpleNamespace(view=ShopView()), wanted=[], want=lambda on: shop.wanted.append(on))
    made = LiveFeature(window, routes, shop, LiveWorker(lambda: routes.planner, list, FakeWatcher))
    window.dev_action.setVisible(True)
    window.store.snapshot = snap
    yield made
    made.close()


def test_it_starts_by_itself_and_can_be_turned_off(qapp, window, feature, snap):  # noqa: F811
    assert window.tab_buttons[feature.tab].text() == "实时" and feature.action.isChecked() and not feature.worker.running
    window.store.loaded.emit(snap)
    assert wait(qapp, lambda: feature.routes.planner is not None and "没找到" in feature.page.text())      # 阵容详情也自己下载好了
    assert wait(qapp, lambda: feature.routes.planner.pairs is PAIRS)                                      # 搭配数据慢，随后换上
    watcher = feature.worker.watcher
    feature.action.setChecked(False)
    assert watcher.closed and not feature.worker.running and window.settings.get(SETTING) is False
    assert "在 ⋯ 菜单里关掉了" in feature.page.text() and not feature.retry.isActive()
    feature.action.setChecked(True)
    assert feature.worker.running and wait(qapp, lambda: "没找到" in feature.page.text())
    names = [a.text() for a in window.menu.actions()]
    assert names.index(feature.action.text()) == names.index(window.dev_action.text()) + 1


def test_the_option_for_smeech_and_collab(qapp, window, feature, planner, snap, game, tmp_path):  # noqa: F811
    """默认关着，点了会记住。合奏是哪几个得看购买框：两个都开着才叫它看。"""
    assert not feature.guest_action.isChecked() and feature.shop.wanted == [False] and feature.worker._met() is None
    names = [a.text() for a in window.menu.actions()]
    assert names.index(feature.guest_action.text()) == names.index(feature.action.text()) + 1
    window.store.loaded.emit(snap)
    assert wait(qapp, lambda: feature.worker.watcher is not None) and feature.worker.watcher.met() is None
    feature.guest_action.trigger()
    assert window.settings.get(GUESTS) is True and feature.shop.wanted == [False, True] and feature.worker.watcher.met() == Met()
    feature.shop.worker.view = ShopView(collab=units("Jhin"), groups=(units("Jhin Olaf"),))
    assert feature.worker.watcher.met() == Met(units("Jhin"), (units("Jhin Olaf"),))
    feature.action.trigger()                                                                             # “实时”关了，也就用不着看购买框
    assert feature.shop.wanted[-1] is False
    feature.action.trigger()
    assert feature.shop.wanted[-1] is True
    feature.guest_action.trigger()
    assert window.settings.get(GUESTS) is False and feature.shop.wanted[-1] is False and feature.worker._met() is None


def test_a_dot_when_something_new_is_there(qapp, window, feature, planner, snap, game):  # noqa: F811
    """没在看这一页时，首选换了、有新的提醒，标签上加个圆点；看过了就没有。"""
    window.store.loaded.emit(snap)
    assert wait(qapp, lambda: feature.worker.watcher is not None)
    window.show_tab(0)
    feature.worker.watcher.views.append(at(planner, game, 330))
    button = window.tab_buttons[feature.tab]
    assert wait(qapp, lambda: button.text() == "实时 ●")
    window.show_tab(feature.tab)
    assert button.text() == "实时"
    window.show_tab(0)
    assert button.text() == "实时"


def test_playing_a_recording(qapp, window, feature, zh, table, tmp_path):  # noqa: F811
    """挑一局认过的录像放：旁边写着他后来走的，能暂停、跳到下一回合；不放了就回去看游戏画面。"""
    rows, end = played(zh, table)
    path = tmp_path / "一局.readings.jsonl"
    save_readings(path, rows, {"end": end})
    window.store.loaded.emit(zh)
    assert wait(qapp, lambda: feature.routes.planner is not None)
    feature.play(path)
    assert window.pages.currentIndex() == feature.tab and not feature.page.controls.isHidden()
    assert wait(qapp, lambda: "他最后走的是 古典乐 锤石，第 2 名" in feature.page.text() and "录像 1/1" in feature.page.text())
    assert isinstance(feature.worker.watcher, Replay)
    for _ in range(8):
        feature.page.buttons["skip"].click()
    assert wait(qapp, lambda: feature.page.live.view.now is not None and feature.page.live.view.now.stage == "4-3")
    assert feature.page.live.view.pick.comp.name == "古典乐 锤石"
    feature.page.buttons["pause"].click()
    assert feature.page.buttons["pause"].text() == "接着放" and wait(qapp, lambda: "暂停" in feature.page.live.note)
    feature.page.buttons["stop"].click()
    assert feature.page.controls.isHidden() and wait(qapp, lambda: "没找到" in feature.page.text())


def test_a_recording_follows_the_option(planner, zh, table, tmp_path):  # noqa: F811
    """放录像时打开、关掉选项，不等下一眼读数就换。"""
    rows, end = played(zh, table)
    path = tmp_path / "一局.readings.jsonl"
    save_readings(path, rows, {"end": end})
    met, now = [None], [0.0]
    tape = Replay(path, lambda: planner, lambda: now[0], lambda: met[0])
    tape.press("skip")
    tape.poll()
    seen = tape.poll().view
    tape.paused = True
    assert tape.poll().view is seen and tape._coach.met is None
    met[0] = Met()
    assert tape.poll().view is not seen and tape._coach.met == Met()


def test_a_file_that_is_not_a_recording(planner, tmp_path):  # noqa: F811
    path = tmp_path / "坏的.readings.jsonl"
    path.write_text("不是读数", encoding="utf-8")
    assert "读不了" in Replay(path, lambda: planner).poll().note
    assert Replay(path, lambda: None).poll().note == "阵容详情还没下载好"


def test_developer_mode_adds_the_page(qapp, window):
    dev = DevFeatures(window)
    try:
        assert [b.text() for b in window.tab_buttons][-3:] == ["选路", "合奏", "实时"]
        assert not dev.shop.wanted and dev.live.worker.shop() is dev.shop.worker.view
        dev.live.guest_action.trigger()
        assert dev.shop.wanted
    finally:
        dev.close()
