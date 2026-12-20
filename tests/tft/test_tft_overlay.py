"""小窗：阵容列表（头像）和搜索、段位、阵容详情（各等级阵容、站位、阵容代码）、目标、散件、海克斯、缩小。

用 Qt 的 offscreen 模式跑。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading  # noqa: E402
import time  # noqa: E402

import pytest  # noqa: E402

# 没有可用的 Qt（例如 Linux 上缺 libEGL）时跳过，和 tests/test_ui.py 一样；Windows 的 CI 会跑
QtWidgets = pytest.importorskip("PySide6.QtWidgets", reason="没有可用的 Qt", exc_type=ImportError)

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QImage  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from tft_fake import fake, load, raw_data, snap  # noqa: E402,F401  （fake、snap 是 fixture）
from tft_helper import advisor  # noqa: E402
from tft_helper.data.snapshot import parse_comp_detail  # noqa: E402
from tft_helper.settings import Settings  # noqa: E402
from tft_helper.ui.icons import IconCache  # noqa: E402
from tft_helper.ui.overlay import Overlay  # noqa: E402
from tft_helper.ui.store import DataStore  # noqa: E402
from tft_helper.ui.widgets import HexBoard, UnitTile  # noqa: E402

MASTER_UP = "CHALLENGER,GRANDMASTER,MASTER"


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def window(qapp, snap, monkeypatch):
    store = DataStore()
    requested: list[str] = []
    rank_calls: list[str] = []
    monkeypatch.setattr(store, "request_detail", requested.append)
    monkeypatch.setattr(store, "set_ranks", rank_calls.append)
    w = Overlay(store, on_quit=lambda: None)
    w.requested = requested
    w.rank_calls = rank_calls
    w._on_loaded(snap)
    w.show()
    qapp.processEvents()
    yield w
    w.close()


def rows(w):
    return w.comps_page.shown_rows()


def give_detail(w, comp_id):
    detail = parse_comp_detail(load(f"comp_details_{comp_id}"), comp_id)
    w.store._details[comp_id] = detail
    w.store.detail_loaded.emit(comp_id, detail)
    return detail


def wait_until(qapp, condition, timeout=10.0):
    deadline = time.time() + timeout
    while not condition() and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()
    return condition()


# ---------------------------------------------------------------------------
# 阵容列表
# ---------------------------------------------------------------------------

def test_lists_visible_comps_sorted_with_unit_icons(window, qapp, snap):
    assert [r.key for r in rows(window)] == ["431004", "431000", "431010", "431022"]
    assert "藏起 1 个冷门" in window.comps_page.count_label.text()
    assert "Set 19 · 19.2b" in window.subtitle.text()
    thresh_row = rows(window)[0]
    assert thresh_row.strip.units() == list(snap.comp("431004").units)
    tiles = {t.unit_id: t for t in thresh_row.strip.tiles}
    assert tiles["DA_Thresh19"].unlockable and not tiles["DA_Jhin19"].unlockable
    assert tiles["DA_Thresh19"].carry
    ashe_tiles = {t.unit_id: t for t in rows(window)[1].strip.tiles}
    assert ashe_tiles["DA_Ashe19"].star == 3 and ashe_tiles["DA_Syndra19"].star == 0
    window.comps_page.show_all.setChecked(True)
    qapp.processEvents()
    assert len(rows(window)) == 5


def test_search_filters_and_reuses_rows(window, qapp):
    first = rows(window)[1]
    window.comps_page.search.setText("艾希")
    window.comps_page.rebuild()
    qapp.processEvents()
    assert [r.key for r in rows(window)] == ["431000"]
    assert "命中：艾希" in rows(window)[0].label.text()
    assert rows(window)[0] is first          # 搜索时不重建行
    window.comps_page.search.setText("")
    window.comps_page.rebuild()
    assert len(rows(window)) == 4


def test_status_shows_rank_and_sample(window):
    text = window.status.text()
    assert "铂金以上" in text and "近 3 天" in text and "万盘" in text


def test_rank_button_changes_ranks_and_remembers(window):
    button = window.comps_page.rank_button
    assert button.text() == "段位 铂金+"
    button._preset("MASTER")
    assert window.rank_calls == [MASTER_UP]
    assert window.settings.get("ranks") == MASTER_UP
    assert button.text() == "段位 大师+"
    # 勾选项：取消王者
    button.actions_by_rank["CHALLENGER"].setChecked(False)
    button._apply()
    assert window.rank_calls[-1] == "GRANDMASTER,MASTER" and button.text() == "段位 大师~宗师"
    # 没变化不发
    button._apply()
    assert len(window.rank_calls) == 2


# ---------------------------------------------------------------------------
# 阵容详情
# ---------------------------------------------------------------------------

def test_open_comp_shows_final_board_unlocks_and_requests_detail(window, qapp, snap):
    page = window.comps_page
    page.open_comp("431004")
    assert page.stack.currentIndex() == 1
    view = page.view
    assert "古典乐 锤石" in view.summary.text()
    assert "无尽之刃" in view.builds.text()
    assert view.final_strip.units() == list(snap.comp("431004").units)
    assert "敌人因【古典乐】" in view.unlocks.text() and "8 级起才算" in view.unlocks.text()
    assert "正在从 MetaTFT 下载" in view.detail_status.text()
    assert not view.level_boards.isVisibleTo(window)
    assert window.requested == ["431004"]
    assert page.copy_code.code == advisor.team_code(snap, snap.comp("431004").units)
    page.back.click()
    assert page.stack.currentIndex() == 0


def test_detail_levels_rolls_boards_and_positions(window, qapp, snap):
    page = window.comps_page
    page.open_comp("431004")
    give_detail(window, "431004")
    view = page.view
    assert view.level_boards.isVisibleTo(window) and not view.detail_status.isVisibleTo(window)
    lb = view.level_boards
    assert sorted(lb.buttons) == [4, 5, 6, 7, 8, 9, 10]
    assert lb.buttons[8].text() == "8级\n4-2\n↻19.3"
    assert lb.buttons[8].property("main") == "true"
    # 默认打开主要 D 牌的等级（速 8 → 8 级）
    assert lb.level == 8 and lb.buttons[8].isChecked()
    assert "平均搜牌 19.3 次" in lb.info.text() and "4-2" in lb.info.text()
    assert len(lb.rows) == 1 and "停在 8 级" in lb.rows[0].header.text()
    assert len(lb.board.cells) == 8
    assert lb.board.cells["DA_Thresh19"] == 25
    assert lb.rows[0].copy.code == advisor.team_code(snap, lb.boards[0].units)
    # 前期：4 级两套，带回合胜率，没有 ★
    lb.buttons[4].click()
    assert lb.level == 4 and len(lb.rows) == 2
    assert "回合胜率" in lb.rows[0].header.text()
    assert all(t.star == 0 for t in lb.rows[0].strip.tiles)
    assert len(lb.board.cells) == 4
    lb.select_board(1)
    assert lb.rows[1].property("target") == "true" and lb.rows[0].property("target") == "false"
    assert set(lb.board.cells) == set(lb.boards[1].units)
    assert "三星率" not in view.extra.text() or "烬" in view.extra.text()


def test_reroll_comp_defaults_to_roll_level_and_marks_three_stars(window, qapp, snap):
    page = window.comps_page
    page.open_comp("431000")
    give_detail(window, "431000")
    lb = page.view.level_boards
    assert lb.level == 6 and "57.1" in lb.buttons[6].text()
    assert lb.rows and all(b.early for b in lb.boards)
    lb.buttons[8].click()
    tiles = {t.unit_id: t for t in lb.rows[0].strip.tiles}
    assert tiles["DA_Ashe19"].star == 3 and lb.board.stars == set(snap.comp("431000").three_stars)
    # 盘数太少的等级按钮是灰的
    assert not lb.buttons[10].isEnabled()


def test_copy_code_puts_team_code_on_clipboard(window, qapp, snap):
    page = window.comps_page
    page.open_comp("431004")
    page.copy_code.click()
    code = advisor.team_code(snap, snap.comp("431004").units)
    assert QGuiApplication.clipboard().text() == code
    assert page.copy_code.text() == "已复制 ✓"
    give_detail(window, "431004")
    row = page.view.level_boards.rows[0]
    row.copy.click()
    assert QGuiApplication.clipboard().text() == row.copy.code != code   # 8 级那套没有史密奇


def test_pin_target_updates_other_pages(window, qapp):
    page = window.comps_page
    page.open_comp("431004")
    page.pin.setChecked(True)
    assert window.tab_buttons[3].text() == "目标 ★"
    target = window.target_page
    assert target.view.isVisibleTo(window.target_page) or not window.target_page.isVisible()
    assert "古典乐 锤石" in target.view.summary.text()
    assert "装备怎么合" in target.view.builds.text()
    assert "要凑的英雄" in target.view.final_title.text()
    assert target.copy_code.code and target.copy_code.code.startswith("02")
    # 散件：无尽之刃是目标阵容要的
    window.items_page.buttons["DA_Component_BFSword"].set_count(1)
    window.items_page.buttons["DA_Component_SparringGloves"].set_count(1)
    text = window.items_page.result.text()
    assert "无尽之刃" in text and "✓" in text
    # 海克斯页最上面是目标阵容推荐的
    first = window.augments_page.rows_box.findChildren(QtWidgets.QLabel)[0]
    assert "目标阵容推荐" in first.text()
    # 详情到了，目标页也显示各等级
    give_detail(window, "431004")
    assert target.view.level_boards.level == 8
    # 取消目标
    target.clear_target.emit()
    assert window.tab_buttons[3].text() == "目标"
    assert not page.pin.isChecked()
    assert "还没有目标阵容" in target.text.text() and not target.view.isVisibleTo(target)


def test_detail_failure_is_shown(window, qapp):
    page = window.comps_page
    page.open_comp("431010")
    window.store.detail_failed.emit("431010", "MetaTFT 返回 HTTP 500")
    assert "没下载到" in page.view.detail_status.text() and "HTTP 500" in page.view.detail_status.text()


# ---------------------------------------------------------------------------
# 其他页
# ---------------------------------------------------------------------------

def test_component_buttons_right_click_decrements(window):
    button = window.items_page.buttons["DA_Component_BFSword"]
    button.set_count(2)
    assert button.text().endswith("×2")
    button.set_count(button.count - 1)
    assert window.items_page.have() == {"DA_Component_BFSword": 1}
    window.items_page._clear()
    assert window.items_page.have() == {}
    assert "点上面的散件" in window.items_page.result.text()


def test_craft_link_opens_comp(window):
    window.items_page.buttons["DA_Component_BFSword"].set_count(1)
    window.items_page.buttons["DA_Component_SparringGloves"].set_count(1)
    assert 'href="comp:' in window.items_page.result.text()
    window.items_page._link("comp:431000")
    assert window.pages.currentIndex() == 0
    assert "主宰 艾希" in window.comps_page.summary.text()


def test_augment_search(window, qapp):
    page = window.augments_page
    page.search.setText("金鳞")
    page.rebuild()
    labels = [lb for lb in page.rows_box.findChildren(QtWidgets.QLabel) if lb.parent() is not None]
    assert len(labels) == 1 and "闪若金鳞" in labels[0].text()
    page._set_rarity("Prismatic")
    assert page.count_label.text().startswith("0")


def test_clicking_a_row_or_its_icons_opens_the_comp(window, qapp):
    row = rows(window)[1]
    QTest.mouseClick(row.strip.tiles[0], Qt.MouseButton.LeftButton)
    assert window.comps_page.stack.currentIndex() == 1
    assert "主宰 艾希" in window.comps_page.summary.text()
    window.comps_page.back.click()
    QTest.mouseClick(rows(window)[0], Qt.MouseButton.LeftButton)
    assert "古典乐 锤石" in window.comps_page.summary.text()


def test_collapse_click_chip_to_expand_and_drag_does_not(window, qapp):
    size = window.size()
    window.collapse()
    assert window.chip.isVisibleTo(window) and not window.panel.isVisibleTo(window)
    # 按住拖一段再松开：只移动，不展开
    start = window.pos()
    QTest.mousePress(window.chip, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
    QTest.mouseMove(window.chip, QPoint(60, 40))
    QTest.mouseRelease(window.chip, Qt.MouseButton.LeftButton, pos=QPoint(60, 40))
    assert window.chip.isVisibleTo(window)
    assert window.pos() != start
    # 点一下：展开回原来的大小
    QTest.mouseClick(window.chip, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
    assert window.panel.isVisibleTo(window) and window.size() == size


def test_failure_message(window):
    window._on_failed("连不上 MetaTFT（api-hc.metatft.com）")
    assert "继续用之前的数据" in window.status.text()


# ---------------------------------------------------------------------------
# 后台下载、换段位
# ---------------------------------------------------------------------------

def test_store_loads_in_background_thread(qapp, fake):
    store = DataStore(client_factory=fake.client)
    w = Overlay(store, on_quit=lambda: None)
    store.refresh()
    assert wait_until(qapp, lambda: store.snapshot is not None)
    assert "19.2b" in w.subtitle.text()
    assert len(rows(w)) == 4
    # 详情也在后台下载，回到界面线程后才记下来并显示
    w.comps_page.open_comp("431004")
    for thread in threading.enumerate():
        if thread.name == "metatft-detail":
            thread.join(10)
    assert store.detail("431004") is None            # 后台下完了，但界面线程还没收到
    assert wait_until(qapp, lambda: store.detail("431004") is not None)
    assert w.comps_page.view.level_boards.level == 8  # 拿得到详情时，界面已经显示了
    w.close()


def test_changing_rank_downloads_only_comp_stats(qapp, fake):
    stats = raw_data()["comps_stats"]
    for row in stats["results"]:
        if row["cluster"] == "431004":          # 在大师以上里锤石变成最差
            n = row["places"][8]
            row["places"] = [0, 0, 0, 0, 0, 0, 0, n, n]
    fake.stats_by_rank[MASTER_UP] = stats
    store = DataStore(client_factory=fake.client)
    settings = Settings()
    w = Overlay(store, on_quit=lambda: None, settings=settings)
    store.refresh()
    assert wait_until(qapp, lambda: store.snapshot is not None)
    before = len(fake.requests)
    w.comps_page.rank_button._preset("MASTER")
    assert wait_until(qapp, lambda: store.snapshot.ranks == MASTER_UP)
    paths = [r.url.path for r in fake.requests[before:]]
    assert paths == ["/tft-comps-api/comps_stats"]
    assert fake.requests[-1].url.params["rank"] == MASTER_UP
    assert [r.key for r in rows(w)][-1] == "431004"
    assert "大师以上" in w.status.text()
    assert settings.get("ranks") == MASTER_UP
    w.close()


def test_store_starts_with_saved_rank(qapp, fake):
    store = DataStore(client_factory=fake.client, ranks="GOLD")
    w = Overlay(store, on_quit=lambda: None)
    store.refresh()
    assert wait_until(qapp, lambda: store.snapshot is not None)
    stats = [r for r in fake.requests if r.url.path.endswith("comps_stats")]
    assert stats[-1].url.params["rank"] == "GOLD"
    assert w.comps_page.rank_button.text() == "段位 黄金"
    w.close()


# ---------------------------------------------------------------------------
# 头像、棋盘
# ---------------------------------------------------------------------------

def _png(color: str) -> bytes:
    image = QImage(8, 8, QImage.Format.Format_ARGB32)
    image.fill(QColor(color))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data.data())


def test_icon_cache_downloads_in_background_and_caches_on_disk(qapp, tmp_path):
    urls: list[str] = []

    def fetch(url: str) -> bytes:
        urls.append(url)
        if "da_missing" in url:
            raise OSError("404")
        return _png("#ff0000")

    icons = IconCache(fetch, tmp_path)
    changed: list[bool] = []
    icons.changed.connect(lambda: changed.append(True))
    assert icons.pixmap("DA_Thresh19") is None              # 第一次：还没有，开始下载
    assert icons.pixmap("DA_Missing19") is None
    assert wait_until(qapp, lambda: icons.pixmap("DA_Thresh19") is not None and changed)
    # 两张图在不同的下载线程里同时下载，先后不一定：只看锤石的那个地址
    thresh = [u for u in urls if "da_thresh19" in u]
    assert "width=64,height=64" in thresh[0] and thresh[0].endswith("/champions/da_thresh19.png")
    assert (tmp_path / "da_thresh19.png").exists()
    assert wait_until(qapp, lambda: "DA_Missing19" in icons._failed)
    assert sum("da_missing19" in u for u in urls) == 2       # 小图不行再试原图，然后放弃
    # 硬盘缓存：新的缓存对象不用再下载
    urls.clear()
    again = IconCache(fetch, tmp_path)
    again.pixmap("DA_Thresh19")
    assert wait_until(qapp, lambda: again.pixmap("DA_Thresh19") is not None)
    assert urls == []
    icons.shutdown()
    again.shutdown()


def test_tiles_and_hex_board_paint(qapp, snap):
    icons = IconCache()
    tile = UnitTile(icons, snap, "DA_Thresh19", star=3, carry=True)
    assert not tile.grab().isNull()
    board = HexBoard(icons)
    board.resize(360, board.heightForWidth(360))
    board.set_units(snap, {"DA_Thresh19": 25, "DA_Jhin19": 7}, stars=["DA_Jhin19"])
    assert not board.grab().isNull()
    # 第一排在上面：25 号格的中心比 7 号格高
    assert board.center(25).y() < board.center(7).y()
    assert board.unit_at(board.center(25)) == "DA_Thresh19"
    assert board.unit_at(board.center(1)) is None
