"""装备评级和适配英雄怎么显示：游戏上的标签（ui/badges.py）、小窗的装备榜（ui/itemtiers.py）、适配英雄的下载（ui/store.py）。

用 Qt 的 offscreen 模式跑；MetaTFT 是假的（tft_fake.py），只有巨型九头蛇有适配英雄的数据。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading  # noqa: E402
import time  # noqa: E402
from dataclasses import replace  # noqa: E402

import pytest  # noqa: E402

QtWidgets = pytest.importorskip("PySide6.QtWidgets", reason="没有可用的 Qt", exc_type=ImportError)

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from tft_fake import HYDRA, fake, snap  # noqa: E402,F401  （fake、snap 是 fixture）
from tft_helper.ui import badges as badges_module  # noqa: E402
from tft_helper.ui import widgets  # noqa: E402
from tft_helper.ui.badges import ItemBadges  # noqa: E402
from tft_helper.ui.icons import IconCache  # noqa: E402
from tft_helper.ui.itemtiers import OPEN_ALL, ItemTiersPage  # noqa: E402
from tft_helper.ui.store import DataStore  # noqa: E402
from tft_helper.ui.theme import TIER_COLORS  # noqa: E402
from tft_helper.vision.items import ItemPick, SeenItem, _room  # noqa: E402
from tft_helper.vision.screen import Rect  # noqa: E402
from tft_helper.vision.watcher import AugmentView  # noqa: E402

GAME = Rect(0, 0, 1920, 1080)
MAIL, BLADE, SILVERMERE = "DA_Artifact_MogulsMail", "DA_Artifact_GamblersBlade", "DA_Artifact_SilvermereDawn"
FIT_PATH = "/tft-stat-api/item_detail"


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def store(qapp, fake, snap):
    s = DataStore(client_factory=fake.client)
    s.accept(snap)
    yield s
    for thread in threading.enumerate():   # 还在下载的等它完，不要拖到下一个测试里
        if thread.name == "metatft-fits":
            thread.join(10)
    qapp.processEvents()


def wait_until(qapp, condition, timeout=10.0):
    deadline = time.time() + timeout
    while not condition() and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()
    return condition()


def pick(snap, *ids: str, game: Rect = GAME, y: float = 990.0) -> ItemPick:
    """选装备的面板上从左到右的几件；空的是没认出来的那张。"""
    slots = [(i, slot - (len(ids) - 1) / 2) for slot, i in enumerate(ids)]
    return ItemPick(tuple(SeenItem(snap.items[i], _room(game, slot, y), 1.0, snap.items[i].name) for i, slot in slots if i),
                    tuple(_room(game, slot, y) for i, slot in slots if not i))


def view(snap, *ids: str, game: Rect = GAME, y: float = 990.0) -> AugmentView:
    return AugmentView(game=game, note="对局中", pick=pick(snap, *ids, game=game, y=y))


def fit_requests(fake) -> list[str]:
    return [r.url.params["itemName"] for r in fake.requests if r.url.path == FIT_PATH]


def png(color: str) -> bytes:
    image = QImage(8, 8, QImage.Format.Format_ARGB32)
    image.fill(QColor(color))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data.data())


# ---------------------------------------------------------------------------
# 适配英雄的下载
# ---------------------------------------------------------------------------

def test_fits_download_once_and_are_kept(qapp, store, fake, snap):
    done = []
    store.fits_loaded.connect(done.append)
    assert store.fits(HYDRA) is None and not store.fits_pending(HYDRA)
    store.request_fits([HYDRA, HYDRA])
    store.request_fits([HYDRA])                    # 正在下载：不再发请求
    assert store.fits_pending(HYDRA)
    assert wait_until(qapp, lambda: done)
    assert done == [HYDRA] and not store.fits_pending(HYDRA) and fit_requests(fake) == [HYDRA]
    assert snap.name(store.fits(HYDRA)[0].unit) == "卡莎"
    store.request_fits([HYDRA])                    # 已经有了
    assert not store.fits_pending(HYDRA)
    # 换了版本以前的不能再用；同一个版本每小时刷新一次，接着用
    store.accept(snap)
    assert store.fits(HYDRA)
    store.accept(replace(snap, patch="19.9"))
    assert store.fits(HYDRA) is None


def test_failed_fits_are_reported_and_can_be_tried_again(qapp, store, fake):
    done = []
    store.fits_loaded.connect(done.append)
    fake.fail.add(FIT_PATH)
    store.request_fits([HYDRA, MAIL])
    assert wait_until(qapp, lambda: len(done) == 2)
    assert sorted(done) == sorted([HYDRA, MAIL])
    assert store.fits(HYDRA) is None and not store.fits_pending(HYDRA)
    fake.fail.clear()
    store.request_fits([HYDRA])
    assert wait_until(qapp, lambda: store.fits(HYDRA) is not None)


def test_changing_ranks_while_fits_download_asks_again(qapp, store, fake, monkeypatch):
    monkeypatch.setattr(store, "_restat", lambda: None)
    store.request_fits([HYDRA])
    for thread in threading.enumerate():
        if thread.name == "metatft-fits":
            thread.join(10)                         # 下载好了，界面线程还没收到
    store.set_ranks("GOLD")
    assert wait_until(qapp, lambda: store.fits(HYDRA) is not None)
    ranks = [r.url.params["rank"] for r in fake.requests if r.url.path == FIT_PATH]
    assert len(ranks) == 2 and ranks[-1] == "GOLD"
    store.set_ranks("SILVER")
    assert store.fits(HYDRA) is None                # 换了段位：以前的不用了


# ---------------------------------------------------------------------------
# 游戏上的标签
# ---------------------------------------------------------------------------

# 巨型九头蛇最适合的四个英雄，按顺序；头像换成纯色，好认画在哪
UNITS = {"DA_Kaisa19": "#ff0000", "DA_Ashe19": "#00ff00", "DA_Graves19": "#0000ff", "DA_Vayne19": "#ffff00"}


@pytest.fixture
def badges(qapp, store, tmp_path, snap):
    colors = {f"{unit.lower()}.png": color for unit, color in UNITS.items()}
    icons = IconCache(lambda url: png(colors.get(url.rsplit("/", 1)[-1], "#808080")), tmp_path)
    b = ItemBadges(store, icons)
    yield b
    b.close()
    icons.shutdown()


def boxes(b: ItemBadges, index: int = 0) -> list[QRectF]:
    """第 index 张标签里从左到右的几个方块（评级、四个头像），按标签填满空处时算。"""
    room = b._labels[index]
    pad, gap = room.height() * 0.07, room.height() * 0.06
    side = min(room.height() - 2 * pad, (room.width() - 2 * pad - gap * 5) / 5)
    left = room.center().x() - (side * 5 + gap * 5 + 2 * pad) / 2 + pad
    top = room.center().y() - side / 2
    return [QRectF(left + (side + gap) * i + (gap if i else 0), top, side, side) for i in range(5)]


def near(color: QColor, expected: str, off: int = 40) -> bool:
    e = QColor(expected)
    return all(abs(a - b) <= off for a, b in zip((color.red(), color.green(), color.blue()), (e.red(), e.green(), e.blue())))


@pytest.fixture
def letters(monkeypatch):
    """画标签时画了哪些档位字母、画在哪。不看画出来的像素：Windows 的 CI 上没有字体，字母画成方框，挑哪个像素都不牢靠。"""
    drawn: list[tuple[str, QRectF]] = []
    for module in (badges_module, widgets):
        monkeypatch.setattr(module, "draw_tier", lambda _p, rect, tier: drawn.append((tier, QRectF(rect))))
    return drawn


def test_tier_square_has_the_color_of_the_tier(qapp):
    image = QImage(100, 100, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor("#000000"))
    p = QPainter(image)
    widgets.draw_tier(p, QRectF(0, 0, 100, 100), "S")
    p.end()
    assert near(image.pixelColor(4, 50), TIER_COLORS["S"], 2)     # 靠边的地方，字母再宽也到不了


def test_label_shows_the_tier_and_the_fitting_champions(qapp, badges, store, snap, letters):
    badges.show_view(view(snap, MAIL, HYDRA, BLADE))
    assert badges.isVisible() and len(badges._labels) == 3 and not badges._gaps
    # 窗口刚好包住三张卡名字下面的空处，不碰别的地方
    rooms = [s.room for s in badges.view.pick.items]
    g = badges.geometry()
    assert g.left() <= rooms[0].left and g.right() >= rooms[2].left + rooms[2].width - 1 and g.height() < 60
    assert g.top() > 990 and g.bottom() < 0.978 * 1080 + 4
    tier, *portraits = boxes(badges, 1)

    def on_label() -> list[tuple[str, QRectF]]:     # 中间那张（巨型九头蛇）上的字母
        letters.clear()
        badges.grab()
        return [(t, r) for t, r in letters if badges._labels[1].contains(r)]

    [(rated, square)] = on_label()                  # 适配英雄还在下载：先画评级，头像的地方空着
    assert rated == snap.item_ratings[HYDRA].tier == "S" and square == tier
    assert not badges.icons._pending
    assert wait_until(qapp, lambda: store.fits(HYDRA) is not None and all(badges.icons.pixmap(u) is not None for u in UNITS))
    image = badges.grab().toImage()
    for rect, color in zip(portraits, UNITS.values()):
        assert near(image.pixelColor(round(rect.center().x()) - 4, round(rect.center().y()) - 4), color)
    rating, *fits = on_label()                      # 每个头像右下角是他带这件装备的档位
    assert rating == (rated, square)
    assert [t for t, _ in fits] == [f.tier for f in store.fits(HYDRA)[:4]] == ["S", "S", "S", "A"]
    for (_, corner), rect in zip(fits, portraits):
        assert corner.contains(rect.bottomRight()) and corner.width() < rect.width() / 2


def test_label_falls_back_to_the_most_common_users(qapp, badges, store, snap):
    # 适配英雄没下载到（测试数据里没有大亨之铠的）：画最常带它的几个，没有字母
    badges.show_view(view(snap, MAIL, HYDRA))
    assert wait_until(qapp, lambda: not store.fits_pending(MAIL) and not store.fits_pending(HYDRA))
    badges.grab()
    popular = snap.item_stats[MAIL].units[:badges.HOLDERS]
    assert popular and set(popular) <= badges.icons._pending | badges.icons._pixmaps.keys()


def test_label_marks_what_it_could_not_read_and_hides_when_done(qapp, badges, store, snap):
    seen = view(snap, MAIL, "", BLADE)
    badges.show_view(seen)
    assert len(badges._labels) == 2 and len(badges._gaps) == 1
    assert not badges.grab().toImage().isNull()
    before = badges._labels
    badges.show_view(view(snap, MAIL, "", BLADE))    # 一样的：不用重新摆
    assert badges._labels is before
    badges.show_view(view(snap, MAIL, "", BLADE, y=980.0))   # 面板还在滑：跟着动
    assert badges._labels is not before
    badges.show_view(AugmentView(game=GAME, note="对局中"))
    assert not badges.isVisible() and badges._labels == []
    badges.show_view(seen)
    badges.show_view(None)
    assert not badges.isVisible()


def test_label_follows_the_window_position_and_scaling(qapp, badges, snap, monkeypatch):
    game = Rect(300, 150, 1920, 1080)
    monkeypatch.setattr(ItemBadges, "dpr", staticmethod(lambda: 1.5))   # 屏幕缩放 150%：逻辑坐标除以 1.5
    badges.show_view(view(snap, MAIL, HYDRA, game=game))
    room = badges.view.pick.items[0].room
    label = badges._labels[0]
    assert badges.x() + label.left() == pytest.approx(room.left / 1.5, abs=0.01)
    assert badges.y() + label.top() == pytest.approx(room.top / 1.5, abs=0.01)
    assert label.width() == pytest.approx(room.width / 1.5)


def test_no_label_before_the_data_is_there(qapp, fake, snap):
    b = ItemBadges(DataStore(client_factory=fake.client), IconCache())
    b.show_view(view(snap, MAIL, HYDRA))
    assert not b.isVisible() and fake.requests == []
    b.close()


# ---------------------------------------------------------------------------
# 装备榜
# ---------------------------------------------------------------------------

@pytest.fixture
def page(qapp, store, snap):
    p = ItemTiersPage(store, IconCache())
    p.resize(400, 640)
    p.set_snapshot(snap)
    p.show()
    qapp.processEvents()
    yield p
    p.close()


def names(page) -> list[str]:
    return [r.item.name for r in page.shown_rows()]


def search(page, qapp, text: str) -> None:
    page.search.setText(text)
    page.rebuild()
    qapp.processEvents()


def test_list_is_sorted_by_rating_and_filtered_by_kind(page, qapp, snap, fake):
    assert len(names(page)) == len(snap.item_ratings) and page.count_label.text() == f"{len(snap.item_ratings)} 件"
    assert names(page)[0] == snap.name(next(iter(snap.item_ratings)))
    page.kind_buttons["artifact"].click()
    qapp.processEvents()
    ratings = [snap.item_ratings[r.item.id] for r in page.shown_rows()]
    assert len(ratings) == 9 and [r.tier for r in ratings] == sorted((r.tier for r in ratings), key="SABCD".index)
    page.kind_buttons["radiant"].click()
    assert len(names(page)) == 5 and all(n.startswith("光明版") for n in names(page))
    page.set_kind("")
    assert len(names(page)) == len(snap.item_ratings)
    text = page.text()
    assert "巨型九头蛇" in text and "神器" in text and "胜率" not in text and "平均" not in text
    assert fit_requests(fake) == []                 # 没点开的不下载适配英雄


def test_a_row_opens_to_show_the_fitting_champions(page, qapp, store, fake, snap):
    row = next(r for r in page.shown_rows() if r.item.id == HYDRA)
    assert not row.expanded and not row.popular.isHidden()
    QTest.mouseClick(row, Qt.MouseButton.LeftButton)
    assert row.expanded and row.popular.isHidden()
    assert "正在下载适配英雄" in row.fits.title.text()
    qapp.processEvents()
    height = row.height()
    assert wait_until(qapp, lambda: row.fits.tiles)
    assert [snap.name(t.unit_id) for t in row.fits.tiles][:4] == ["卡莎", "艾希", "格雷福斯", "薇恩"]
    assert [t.tier for t in row.fits.tiles][:5] == ["S", "S", "S", "A", "B"] and "适配英雄" in row.fits.title.text()
    assert row.height() == height > 100             # 下载好了下面的行不往下跳
    assert not row.grab().isNull()
    QTest.mouseClick(row, Qt.MouseButton.LeftButton)
    assert not row.expanded and not row.popular.isHidden() and fit_requests(fake) == [HYDRA]


def test_a_row_still_opens_fully_after_the_list_was_filtered(page, qapp):
    # 换几次种类再点开：以前这一行还是收起来时的高度，字和头像挤成一团
    for kind in ("artifact", "", "artifact"):
        page.set_kind(kind)
        qapp.processEvents()
    row = page.shown_rows()[4]
    closed = row.height()
    row.set_expanded(True)
    for _ in range(5):
        qapp.processEvents()
    assert row.height() == row.heightForWidth(row.width()) > 2 * closed
    row.set_expanded(False)
    for _ in range(5):
        qapp.processEvents()
    assert row.height() == closed


def test_searching_a_few_items_opens_them_all(page, qapp, store, fake, snap):
    search(page, qapp, "九头蛇")
    assert names(page) == ["巨型九头蛇"] and page.shown_rows()[0].expanded
    assert wait_until(qapp, lambda: store.fits(HYDRA) is not None)
    search(page, qapp, "纹章")                       # 太多：不展开
    assert len(names(page)) == 16 > OPEN_ALL and not any(r.expanded for r in page.shown_rows())
    search(page, qapp, "没有这件")
    assert names(page) == [] and page.count_label.text() == "0 件"
    search(page, qapp, "")
    assert len(names(page)) == len(snap.item_ratings)


def test_unrated_items_are_found_by_searching_only(qapp, store, snap):
    ratings = {k: v for k, v in snap.item_ratings.items() if k != SILVERMERE}
    p = ItemTiersPage(store, IconCache())
    p.set_snapshot(replace(snap, item_ratings=ratings))
    p.show()
    assert "密银黎明" not in names(p)
    search(p, qapp, "密银")
    assert names(p) == ["密银黎明"] and "没有评级" in p.text()
    p.close()


def test_new_data_is_listed_when_the_page_is_looked_at(qapp, store, snap):
    p = ItemTiersPage(store, IconCache())
    p.set_snapshot(snap)
    assert p.shown_rows() == []                      # 没显示：先不列（一百多行）
    p.show()
    assert len(p.shown_rows()) == len(snap.item_ratings)
    p.set_snapshot(replace(snap, item_ratings={HYDRA: snap.item_ratings[HYDRA]}))
    assert names(p) == ["巨型九头蛇"]
    p.close()


def test_recognized_items_are_listed_on_top(page, qapp, store, snap):
    assert page.live.isHidden()
    page.set_live([snap.items[MAIL], snap.items[HYDRA]], missing=1)
    assert not page.live.isHidden()
    text = page.text()
    assert "刚认出的装备" in text and "大亨之铠" in text and "还有 1 件没认出来" in text
    assert wait_until(qapp, lambda: store.fits(HYDRA) is not None and not store.fits_pending(MAIL))
    tiles = [t for t in page.live.findChildren(QtWidgets.QWidget) if type(t).__name__ == "UnitTile" and t.isVisibleTo(page)]
    assert {"DA_Kaisa19", "DA_Ashe19"} <= {t.unit_id for t in tiles if t.tier == "S"}
    page.area.verticalScrollBar().setValue(200)
    page.resize(300, 240)                            # 小窗缩得很矮：跟着列表滚动，不挤成一团
    page.set_live([snap.items[HYDRA], snap.items[MAIL], snap.items[BLADE]])
    assert wait_until(qapp, lambda: not store.fits_pending(BLADE))
    assert page.live.height() >= page.live.heightForWidth(page.live.width()) > 200
    assert page.area.verticalScrollBar().value() == 0
    page.set_live(())
    assert page.live.isHidden() and "刚认出的装备" not in page.text()
