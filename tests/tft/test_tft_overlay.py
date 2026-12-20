"""小窗：阵容列表和搜索、阵容详情、设为目标、散件合成、海克斯、缩小。用 Qt 的 offscreen 模式跑。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import time  # noqa: E402

import pytest  # noqa: E402

# 没有可用的 Qt（例如 Linux 上缺 libEGL）时跳过，和 tests/test_ui.py 一样；Windows 的 CI 会跑
QtWidgets = pytest.importorskip("PySide6.QtWidgets", reason="没有可用的 Qt", exc_type=ImportError)

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from tft_fake import fake, load, snap  # noqa: E402,F401  （fake、snap 是 fixture）
from tft_helper.data.snapshot import parse_comp_detail  # noqa: E402
from tft_helper.ui.overlay import ClickableRow, Overlay  # noqa: E402
from tft_helper.ui.store import DataStore  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def window(qapp, snap, monkeypatch):
    store = DataStore()
    requested: list[str] = []
    monkeypatch.setattr(store, "request_detail", requested.append)
    w = Overlay(store, on_quit=lambda: None)
    w.requested = requested
    w._on_loaded(snap)
    w.show()
    qapp.processEvents()
    yield w
    w.close()


def rows(w):
    return [r for r in w.comps_page.rows_box.findChildren(ClickableRow) if r.parent() is not None and r.isVisibleTo(w)]


def test_lists_visible_comps_sorted(window, qapp):
    assert [r.key for r in rows(window)] == ["431004", "431000", "431010", "431022"]
    assert "藏起 1 个冷门" in window.comps_page.count_label.text()
    assert "Set 19 · 19.2b" in window.subtitle.text()
    window.comps_page.show_all.setChecked(True)
    qapp.processEvents()
    assert len(rows(window)) == 5


def test_search_filters(window, qapp):
    window.comps_page.search.setText("艾希")
    window.comps_page.rebuild()
    qapp.processEvents()
    assert [r.key for r in rows(window)] == ["431000"]
    assert "命中：艾希" in rows(window)[0].label.text()


def test_open_comp_requests_detail_and_renders_it(window, qapp):
    page = window.comps_page
    page.open_comp("431004")
    assert page.stack.currentIndex() == 1
    assert "古典乐 锤石" in page.summary.text() and "无尽之刃" in page.summary.text()
    assert "正在从 MetaTFT 下载" in page.extra.text()
    assert window.requested == ["431004"]
    detail = parse_comp_detail(load("comp_details_431004"), "431004")
    window.store._details["431004"] = detail
    window.store.detail_loaded.emit("431004", detail)
    assert "升级节奏" in page.extra.text() and "4-2" in page.extra.text()
    page.back.click()
    assert page.stack.currentIndex() == 0


def test_pin_target_updates_other_pages(window, qapp):
    page = window.comps_page
    page.open_comp("431004")
    page.pin.setChecked(True)
    assert window.tab_buttons[3].text() == "目标 ★"
    assert "古典乐 锤石" in window.target_page.text.text()
    assert "装备怎么合" in window.target_page.text.text()
    # 散件：无尽之刃是目标阵容要的
    window.items_page.buttons["DA_Component_BFSword"].set_count(1)
    window.items_page.buttons["DA_Component_SparringGloves"].set_count(1)
    text = window.items_page.result.text()
    assert "无尽之刃" in text and "✓" in text
    # 海克斯页最上面是目标阵容推荐的
    first = window.augments_page.rows_box.findChildren(QtWidgets.QLabel)[0]
    assert "目标阵容推荐" in first.text()
    # 取消目标
    window.target_page.clear_target.emit()
    assert window.tab_buttons[3].text() == "目标"
    assert not page.pin.isChecked()
    assert "还没有目标阵容" in window.target_page.text.text()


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


def test_clicking_a_row_opens_the_comp(window, qapp):
    row = rows(window)[1]
    QTest.mouseClick(row, Qt.MouseButton.LeftButton)
    assert window.comps_page.stack.currentIndex() == 1
    assert "主宰 艾希" in window.comps_page.summary.text()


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


def test_store_loads_in_background_thread(qapp, fake):
    store = DataStore(client_factory=fake.client)
    w = Overlay(store, on_quit=lambda: None)
    store.refresh()
    deadline = time.time() + 10
    while store.snapshot is None and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    assert store.snapshot is not None
    assert "19.2b" in w.subtitle.text()
    assert len(rows(w)) == 4
    # 详情也在后台下载，回到界面线程后显示
    w.comps_page.open_comp("431004")
    deadline = time.time() + 10
    while store.detail("431004") is None and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()
    assert "升级节奏" in w.comps_page.extra.text()
    w.close()


def test_failure_message(window):
    window._on_failed("连不上 MetaTFT（api-hc.metatft.com）")
    assert "继续用之前的数据" in window.status.text()
