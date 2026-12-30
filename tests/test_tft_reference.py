"""小窗阵容页的参考（ui/reference.py）：tactics.tools 的平均名次、主 C 的搭配、史密奇怎么解锁。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import dataclasses  # noqa: E402
import time  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402

QtWidgets = pytest.importorskip("PySide6.QtWidgets", reason="没有可用的 Qt", exc_type=ImportError)

from pair_fake import FakeExplorers, Played  # noqa: E402
from test_tft_check import TOTAL, FakeSites, units_page  # noqa: E402
from tft_fake import snap  # noqa: E402,F401  （fixture）
from tft_helper import wide  # noqa: E402
from tft_helper.data.tactics import TacticsClient  # noqa: E402
from tft_helper.ui.overlay import Overlay  # noqa: E402
from tft_helper.ui.store import DataStore  # noqa: E402

THRESH, QIYANA = "431004", "431010"
HERO, GALIO, JHIN, NASUS = "DA_Thresh19", "DA_Galio19", "DA_Jhin19", "DA_Nasus19"


class Sites(FakeSites):
    """阵容统计用 FakeSites 的，Explorer 照几种棋盘现算：锤石和加里奥一起时好得多，和烬一起没差别。"""

    def __init__(self) -> None:
        super().__init__()
        self.explorers = FakeExplorers()
        self.explorers.boards = (
            Played(3000, 2, 9, {HERO: 2, GALIO: 2}, {"DA_Virtuosos19": 1}),
            Played(3000, 5, 9, {HERO: 2, JHIN: 2}, {}),
            Played(2000, 8, 8, {HERO: 1, NASUS: 1}, {"DA_Virtuosos19": 1}),
        )

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.host in self.down:
            return httpx.Response(503)
        if request.url.host == "d3.tft.tools":
            return self.explorers.handler(request)
        if request.url.path.startswith("/units"):
            units = {HERO: (8000, 4.6), GALIO: (3000, 4.4), JHIN: (3000, 4.5), NASUS: (2000, 4.5)}
            return httpx.Response(200, text=units_page(self.patch, 3, units, {"DA_Virtuosos19__1": (5000, 4.5)}, TOTAL))
        return super().handler(request)


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def sites() -> Sites:
    return Sites()


@pytest.fixture
def window(qapp, snap, sites, monkeypatch):
    store = DataStore()
    monkeypatch.setattr(store, "request_detail", lambda _comp: None)
    w = Overlay(store, on_quit=lambda: None, tactics=lambda: TacticsClient(transport=httpx.MockTransport(sites.handler)))
    w._on_loaded(snap)
    w.show()
    yield w
    w.close()


def wait_until(qapp, condition, timeout=10.0):
    deadline = time.time() + timeout
    while not condition() and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()
    assert condition()


def row(w, comp_id):
    return next(r for r in w.comps_page.shown_rows() if r.key == comp_id)


def test_list_shows_both_averages(qapp, window):
    assert "/" not in row(window, THRESH).label.text().split("平均")[1].split("前四")[0].replace("</span>", "")      # 还没下好
    wait_until(qapp, lambda: window.reference.site is not None)
    thresh, qiyana = row(window, THRESH).label.text(), row(window, QIYANA).label.text()
    assert "4.17" in thresh and "4.45" in thresh and ">!<" in thresh          # 差 0.28，有感叹号
    assert "4.13" in qiyana and ">!<" not in qiyana
    assert "tactics.tools" in window.status.text() and "tactics.tools" in window.comps_page.count_label.toolTip()
    window.comps_page.search.setText("锤石")
    window.comps_page.rebuild()
    assert "4.45" in row(window, THRESH).label.text()                          # 搜索以后还在


def test_detail_shows_second_opinion_partners_and_smeech(qapp, window, snap):
    window.open_comp(THRESH)                                                   # 对照还没下好就打开了
    wait_until(qapp, lambda: (n := window.reference.notes(THRESH)) is not None and n.partners is not None)
    view = window.comps_page.view
    assert "两家差 0.28，MetaTFT 给得高" in view.summary.text() and "4.31（A 档）" in view.summary.text()
    assert "和 锤石 合得来" in view.partners_title.text() and view.partners_strip.units() == [GALIO]
    tile = view.partners_strip.tiles[0]
    assert tile.caption.startswith("-2.") and "一起时平均 2.00" in tile.toolTip() and "3,000 局" in tile.toolTip()
    assert "古典乐" in view.partners_traits.text().replace("\u2060", "")
    smeech = view.smeech.text()
    assert not view.smeech.isHidden() and "解锁史密奇" in smeech and "换上" in smeech and "多开" in smeech

    window.open_comp(QIYANA)                                                   # 没有史密奇的阵容不说他
    assert view.smeech.isHidden() and view.partners_title.isHidden() and "4.13" in view.summary.text()
    wait_until(qapp, lambda: window.reference.notes(QIYANA) is not None)
    assert view.smeech.isHidden()


def test_target_page_only_says_how_to_unlock_smeech(qapp, window):
    wait_until(qapp, lambda: window.reference.site is not None)
    window._on_target(THRESH)
    wait_until(qapp, lambda: window.reference.notes(THRESH) is not None)
    view = window.target_page.view
    assert not view.smeech.isHidden() and view.partners_title.isHidden() and "tactics.tools" not in view.summary.text()


def test_nothing_changes_when_the_other_site_is_down(qapp, window, sites, snap):
    wait_until(qapp, lambda: not window.reference._busy)
    window.reference._made = ("", -1, 0.0)
    sites.down = {"tactics.tools", "api.tft.tools", "d3.tft.tools"}
    window.reference.set_snapshot(snap)
    assert window.reference.stat(THRESH) is None
    window.open_comp(THRESH)
    wait_until(qapp, lambda: not window.reference._busy and window.reference.notes(THRESH) is not None)
    notes = window.reference.notes(THRESH)
    assert notes.partners is None and notes.swaps                              # 史密奇不用联网
    window._show_sources()
    assert "tactics.tools" not in window.status.text() and "MetaTFT" in window.status.text()


def test_other_patch_is_not_compared(qapp, window, sites, snap):
    wait_until(qapp, lambda: not window.reference._busy)
    sites.patch = "19.2b"
    newer = dataclasses.replace(snap, patch="19.3")
    window.reference.set_snapshot(newer)
    wait_until(qapp, lambda: not window.reference._busy)
    assert window.reference.site is None and window.reference.stat(THRESH) is None


def test_same_data_is_not_downloaded_again_within_six_hours(qapp, window, sites, snap):
    wait_until(qapp, lambda: window.reference.site is not None)
    asked = len(sites.requests)
    window.reference.set_snapshot(dataclasses.replace(snap))
    qapp.processEvents()
    assert not window.reference._busy and window.reference.stat(THRESH) is not None and len(sites.requests) == asked


def test_offline_window_never_asks_the_other_site(qapp, snap):
    w = Overlay(DataStore(), on_quit=lambda: None)
    w._on_loaded(snap)
    assert not w.reference._busy and w.reference.site is None
    w.close()


def test_smeech_text_needs_him_in_the_comp(snap):
    assert wide.SMEECH in snap.comp(THRESH).units and wide.SMEECH not in snap.comp(QIYANA).units
