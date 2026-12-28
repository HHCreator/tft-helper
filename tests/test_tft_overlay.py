"""小窗：阵容列表（头像）和搜索、段位、阵容详情（装备图标、装备优先级、优先给谁带、各等级阵容、站位、阵容代码）、
目标、散件、海克斯、缩小。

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

from tft_fake import HYDRA, fake, load, raw_data, snap  # noqa: E402,F401  （fake、snap 是 fixture）
from tft_helper import advisor  # noqa: E402
from tft_helper.data.snapshot import parse_comp_detail  # noqa: E402
from tft_helper.settings import Settings  # noqa: E402
from tft_helper.ui.icons import IconCache  # noqa: E402
from tft_helper.ui.overlay import Overlay  # noqa: E402
from tft_helper.ui.store import DataStore  # noqa: E402
from tft_helper.ui.widgets import HexBoard, ItemTile, UnitTile  # noqa: E402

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
    # 主 C 出装：头像 + 三件装备的图标（合成散件画在图标下面）
    comp = snap.comp("431004")
    assert [r.build.unit for r in view.build_rows] == [b.unit for b in comp.builds]
    jhin = next(r for r in view.build_rows if r.build.unit == "DA_Jhin19")
    assert "DA_InfinityEdge" in jhin.items()
    assert jhin.tiles[0].recipe and "无尽之刃" in jhin.tiles[jhin.items().index("DA_InfinityEdge")].toolTip()
    # 装备优先级：详情没到时先用阵容榜里的几件（没有“谁带”）
    assert view.priority.items()[:2] == ["DA_GargoyleStoneplate", "DA_InfinityEdge"]
    assert not view.priority.tiles[0].holder
    assert not view.carriers_box.isVisibleTo(window)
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
    assert "装备怎么合" in target.view.builds_title.text() and target.view.build_rows
    assert "要凑的英雄" in target.view.final_title.text()
    assert target.copy_code.code and target.copy_code.code.startswith("02")
    # 散件：无尽之刃是目标阵容要的
    window.items_page.buttons["DA_Component_BFSword"].set_count(1)
    window.items_page.buttons["DA_Component_SparringGloves"].set_count(1)
    text = window.items_page.text()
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


def test_detail_item_priority_and_carriers(window, qapp, snap):
    page = window.comps_page
    page.open_comp("431004")
    detail = give_detail(window, "431004")
    view = page.view
    # 装备优先级：按出场率，只列成装和纹章；百分比=平均每局几件，小头像=最常带它的英雄
    first = view.priority.tiles[0]
    assert first.item_id == "DA_GargoyleStoneplate" and first.caption == "108%" and first.holder == "DA_Thresh19"
    assert first.recipe == ("DA_Component_ChainVest", "DA_Component_NegatronCloak")
    assert "谁带：锤石" in first.toolTip() and "平均每局 1.08 件" in first.toolTip()
    assert len(view.priority.tiles) == view.PRIORITY_TOP
    assert all(snap.items[t.item_id].kind in ("craftable", "emblem") for t in view.priority.tiles)
    # 优先给谁带装备：锤石、烬、弗拉基米尔、梅尔（带满 3 件不到 10% 的不算）
    assert view.carriers_box.isVisibleTo(window)
    blocks = view.carrier_blocks
    assert [b.carrier.unit for b in blocks] == ["DA_Thresh19", "DA_Jhin19", "DA_Vladimir19", "DA_Mel19", "DA_Smeech19"]
    thresh = blocks[0]
    assert "带满 3 件 95%" in thresh.header.text()
    assert thresh.common.items()[0] == "DA_GargoyleStoneplate" and thresh.common.tiles[0].caption == "96%"
    assert [r.items() for r in thresh.builds] == [list(b.items) for b in detail.builds_for("DA_Thresh19")]
    text = thresh.builds[0].text.text()
    assert "出场 </span>28%" in text and "4.12" in text and "(-0.15)" in text   # 带满 3 件时 28% 用这一套
    # 目标页：同样的几块，整套每人两套
    page.pin.setChecked(True)
    target = window.target_page.view
    assert [b.carrier.unit for b in target.carrier_blocks][:2] == ["DA_Thresh19", "DA_Jhin19"]
    assert len(target.carrier_blocks[0].builds) == 2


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
    assert button.text() == "暴风大剑" and "左键 +1" in button.toolTip()
    button.set_count(2)
    assert button.text().endswith("×2")
    QTest.mouseClick(button, Qt.MouseButton.RightButton)
    assert window.items_page.have() == {"DA_Component_BFSword": 1}
    window.items_page._clear()
    assert window.items_page.have() == {}
    assert "点上面的散件" in window.items_page.text()


def test_craft_rows_use_item_icons(window):
    page = window.items_page
    page.buttons["DA_Component_BFSword"].set_count(1)
    page.buttons["DA_Component_SparringGloves"].set_count(1)
    tiles = [t for row in page.rows for t in row.findChildren(ItemTile)]
    crafted = [t for t in tiles if t.recipe]
    assert crafted and crafted[0].item_id == "DA_InfinityEdge"
    assert crafted[0].recipe == ("DA_Component_BFSword", "DA_Component_SparringGloves")
    # 适合的阵容后面是用得上的装备图标
    assert any(t.item_id == "DA_InfinityEdge" and not t.recipe for t in tiles)
    page.buttons["DA_Component_SparringGloves"].set_count(0)
    assert "凑不成" in page.text()


def test_items_page_recommends_comps_and_plans_components(window):
    page = window.items_page
    for comp_id in ("DA_Component_BFSword", "DA_Component_SparringGloves", "DA_Component_RecurveBow"):
        page.buttons[comp_id].set_count(1)
    advice = page.advice
    assert advice is not None and advice.good
    assert {p.comp.id for p in advice.good} == {"431004", "431000", "431022"}
    text = page.text()
    assert "推荐阵容" in text and "怎么合" in text
    # 默认看推荐第一的阵容怎么合：无尽现在合，弓留着等拳套合轻语
    assert page.plan is advice.good[0]
    assert "现在合" in text and "留着" in text and "最后的轻语" in text
    # 点另一个阵容的“怎么合”
    other = advice.good[1].comp.id
    page._link("plan:" + other)
    assert page.plan is not None and page.plan.comp.id == other
    assert f"怎么合：{advice.good[1].comp.name}" in page.text()


def test_items_page_built_items_and_transitional_hint(window, qapp):
    page = window.items_page
    assert not page.built_panel.isVisibleTo(page)
    page.built_toggle.setChecked(True)
    assert page.built_panel.isVisibleTo(page)
    assert "DA_Morellonomicon" in page.built_buttons and "DA_Component_BFSword" not in page.built_buttons
    # 只有通用装备的散件：看不出玩什么，提示先合过渡装
    page.buttons["DA_Component_ChainVest"].set_count(1)
    page.buttons["DA_Component_NegatronCloak"].set_count(1)
    text = page.text()
    assert "还看不出该玩什么" in text and "石像鬼石板甲（肉装）" in text
    # 已经合好的装备：莫雷洛给锤石阵容的弗拉基米尔，狂徒是过渡装
    page._clear()
    page.built_buttons["DA_Morellonomicon"].set_count(1)
    page.built_buttons["DA_WarmogsArmor"].set_count(1)
    page.buttons["DA_Component_BFSword"].set_count(1)
    page.buttons["DA_Component_SparringGloves"].set_count(1)
    assert page.built() == {"DA_Morellonomicon": 1, "DA_WarmogsArmor": 1}
    assert page.built_strip.items() == ["DA_Morellonomicon", "DA_WarmogsArmor"]
    page._link("plan:431004")
    text = page.text()
    assert "已经有" in text and "弗拉基米尔" in text
    assert "狂徒铠甲" in text and "过渡装（肉装）" in text
    page._clear()
    assert page.built() == {} and page.have() == {} and page.built_strip.items() == []


def test_items_page_target_plan_comes_first(window):
    window.comps_page.open_comp("431010")
    window.comps_page.pin.setChecked(True)
    page = window.items_page
    page.buttons["DA_Component_BFSword"].set_count(1)
    page.buttons["DA_Component_SparringGloves"].set_count(1)
    # 奇亚娜不用无尽，不在推荐里，但它是目标阵容：“怎么合”先看它
    assert page.plan is not None and page.plan.comp.id == "431010"
    assert "目标阵容" in page.text()
    window.target_page.clear_target.emit()


def test_craft_link_opens_comp(window):
    window.items_page.buttons["DA_Component_BFSword"].set_count(1)
    window.items_page.buttons["DA_Component_SparringGloves"].set_count(1)
    assert 'href="comp:' in window.items_page.text()
    window.items_page._link("comp:431000")
    assert window.pages.currentIndex() == 0
    assert "主宰 艾希" in window.comps_page.summary.text()


def test_items_tab_switches_between_crafting_and_the_item_ratings(window, qapp, snap):
    window.tab_buttons[1].click()
    tab = window.items_tab
    assert [b.text() for b in tab.buttons] == ["合装备", "装备榜"] and window.items_page.isVisible()
    tab.buttons[1].click()
    qapp.processEvents()
    assert window.item_tiers.isVisible() and not window.items_page.isVisible()
    assert len(window.item_tiers.shown_rows()) == len(snap.item_ratings)
    window.tab_buttons[0].click()
    window.tab_buttons[1].click()                 # 切走再切回来：还停在装备榜
    assert window.item_tiers.isVisible()
    tab.buttons[0].click()
    assert window.items_page.isVisible()


def test_augment_search(window, qapp):
    page = window.augments_page
    page.search.setText("金鳞")
    page.rebuild()
    labels = [lb for lb in page.rows_box.findChildren(QtWidgets.QLabel) if lb.parent() is not None]
    assert len(labels) == 1 and "闪若金鳞" in labels[0].text()
    page._set_rarity("Prismatic")
    assert page.count_label.text().startswith("0")


def test_augments_filter_by_kind_and_search_by_label(window, qapp):
    page = window.augments_page
    names = lambda: [lb.text() for lb in page.rows_box.findChildren(QtWidgets.QLabel) if lb.parent() is not None]  # noqa: E731
    everything = len(names())
    page._set_kind("装备")
    gear = names()
    assert 0 < len(gear) < everything and all("装备" in text for text in gear)
    assert any("闪若金鳞" in text for text in gear)             # 又给装备又给钱的，两类里都有
    page._set_kind("经济")
    assert any("闪若金鳞" in text for text in names())
    page._set_kind("")
    page.search.setText("要连败")
    page.rebuild()
    (only,) = names()
    assert "存心失利" in only and "大量经济" in only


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


def test_changing_rank_downloads_only_the_place_stats(qapp, fake):
    items = raw_data()["items_matches"]
    for row in items["results"]:
        if row["itemName"] == HYDRA:            # 在大师以上里巨型九头蛇变成最差
            row["places"] = [0] * 7 + [sum(row["places"])]
    fake.items_by_rank[MASTER_UP] = items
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
    assert store.snapshot.item_ratings[HYDRA].tier == "S"
    before = len(fake.requests)
    w.comps_page.rank_button._preset("MASTER")
    assert wait_until(qapp, lambda: store.snapshot.ranks == MASTER_UP)
    new = fake.requests[before:]
    assert {r.url.path for r in new} == {"/tft-comps-api/comps_stats", "/tft-stat-api/items_matches"} and len(new) == 2
    assert all(r.url.params["rank"] == MASTER_UP for r in new)
    assert [r.key for r in rows(w)][-1] == "431004"
    assert store.snapshot.item_ratings[HYDRA].tier == "D"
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


def test_item_icons_download_to_items_folder(qapp, tmp_path):
    urls: list[str] = []

    def fetch(url: str) -> bytes:
        urls.append(url)
        return _png("#00ff00")

    icons = IconCache(fetch, tmp_path)
    assert icons.item_pixmap("DA_InfinityEdge") is None
    assert wait_until(qapp, lambda: icons.item_pixmap("DA_InfinityEdge") is not None)
    assert urls[0].endswith("/file/metatft/items/da_infinityedge.png") and "width=64,height=64" in urls[0]
    assert (tmp_path / "items" / "da_infinityedge.png").exists()
    icons.shutdown()


def test_item_tile_paints_icon_recipe_and_caption(qapp, snap, tmp_path):
    def fetch(url: str) -> bytes:
        return _png("#ff0000" if "infinityedge" in url else "#0000ff")

    icons = IconCache(fetch, tmp_path)
    keys = ("DA_InfinityEdge", "DA_Component_BFSword", "DA_Component_SparringGloves")
    for key in keys:
        icons.item_pixmap(key)
    icons.pixmap("DA_Jhin19")   # 小字前的英雄头像也先下好（不然画的时候才开始下载，测试结束时下载线程还拿着它）
    assert wait_until(qapp, lambda: all(icons.item_pixmap(k) is not None for k in keys) and icons.pixmap("DA_Jhin19") is not None)
    tile = ItemTile(icons, snap, "DA_InfinityEdge", size=28, recipe=True, caption="89%", holder="DA_Jhin19",
                    tooltip_lines=["谁带：烬 94%"])
    assert tile.recipe == ("DA_Component_BFSword", "DA_Component_SparringGloves")
    assert "无尽之刃" in tile.toolTip() and "暴风大剑 + 拳套" in tile.toolTip() and "谁带：烬 94%" in tile.toolTip()
    image = tile.grab().toImage()
    center = image.pixelColor(tile.width() // 2, 14)
    assert center.red() > 200 and center.blue() < 60                 # 装备图标
    part = image.pixelColor((tile.width() - 2 * tile.part - 2) // 2 + tile.part // 2, 28 + 2 + tile.part // 2)
    assert part.blue() > 200 and part.red() < 60                      # 下面的散件
    assert tile.height() == 28 + 2 + tile.part + 2 + tile.holder_size + 1
    plain = ItemTile(icons, snap, "DA_InfinityEdge", size=20)
    assert plain.size == 20 and not plain.recipe and plain.height() == 21
    icons.shutdown()
