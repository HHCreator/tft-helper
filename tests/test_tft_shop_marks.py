"""购买框上的标记、小窗的“合奏”页、⋯ 菜单里的开关（开发者功能，dev/shop_marks.py）。画面是画出来的，见 shop_fake.py。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import time  # noqa: E402

import numpy as np  # noqa: E402
import pytest  # noqa: E402
from PIL import Image  # noqa: E402

QtWidgets = pytest.importorskip("PySide6.QtWidgets", reason="没有可用的 Qt", exc_type=ImportError)

from PySide6.QtGui import QImage  # noqa: E402

from shop_fake import COLLAB, SONA, Card, Film, ShopPainter, collab_snapshot, marks, replace  # noqa: E402
from tft_fake import raw_data  # noqa: E402
from tft_helper.data.snapshot import build_snapshot  # noqa: E402
from tft_helper.dev.shop import ShopCard, ShopView, card_rect  # noqa: E402
from tft_helper.dev.shop_marks import SETTING, CollabPage, ShopFeature, ShopMarks, ShopWorker, guide_html, tags  # noqa: E402
from tft_helper.settings import Settings  # noqa: E402
from tft_helper.ui.icons import IconCache  # noqa: E402
from tft_helper.ui.overlay import Overlay  # noqa: E402
from tft_helper.ui.store import DataStore  # noqa: E402
from tft_helper.vision.screen import Rect  # noqa: E402

KAYN, DRAVEN, ANNIE, JHIN, VI = (f"DA_{n}19" for n in ("Kayn", "Draven", "Annie", "Jhin", "Vi"))
YELLOW, CYAN = (255, 230, 0), (25, 227, 255)


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture(scope="module")
def snap():
    return collab_snapshot()


@pytest.fixture
def overlay(qapp):
    labels = ShopMarks()
    yield labels
    labels.close()


def view(game: Rect, bar_dx: float = 0, **what: str) -> ShopView:
    """五张牌，按英雄名写明哪张是 owned、collab、planned，可以好几样都是。"""
    cards = [ShopCard(slot, f"DA_{name}19", card_rect(game, slot, bar_dx), *(word in what.get(name, "") for word in ("collab", "owned", "planned")))
             for slot, name in enumerate(("Kayn", "Draven", "Annie", "Jhin", "Vi"))]
    return ShopView(game, tuple(cards), tuple(c.unit for c in cards if c.collab), shown=True)


def painted(labels: ShopMarks, game: Rect) -> np.ndarray:
    """标记窗口画的东西，放回整个游戏画面那么大的透明图里（RGBA）。"""
    out = np.zeros((game.height, game.width, 4), np.uint8)
    if labels.isVisible():
        image = labels.grab().toImage().convertToFormat(QImage.Format.Format_RGBA8888)
        pixels = np.frombuffer(bytes(image.constBits()), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)[:, :image.width()]
        x, y = labels.x() - game.left, labels.y() - game.top
        room = out[y:y + image.height(), x:x + image.width()]
        room[:] = pixels[:room.shape[0], :room.shape[1]]
    return out


def near(spot: np.ndarray, color: tuple[int, int, int]) -> bool:
    """这一小块里有没有这个颜色（线的边上是半透明的，所以不只看一个像素）。"""
    return bool(((spot[..., 3] > 240) & (np.abs(spot[..., :3].astype(int) - color).max(axis=-1) <= 6)).any())


# ---- 标记 ----------------------------------------------------------------------


@pytest.mark.parametrize("game", [Rect(0, 0, 1920, 1080), Rect(100, 40, 1280, 720), Rect(0, 0, 2560, 1440), Rect(0, 0, 3440, 1440)])
def test_frames_and_tags(overlay, game):
    overlay.show_view(view(game, 67, Kayn="owned", Annie="collab", Vi="owned collab"))
    image, scale = painted(overlay, game), game.height / 1080

    def at(slot: int, x: float, y: float) -> np.ndarray:
        """第几张牌上的一点（周围 3×3）：从牌的左上角（画的上沿）算，1080p 时的像素。"""
        card = card_rect(game, slot, 67)
        row, column = round(card.top - game.top + y * scale), round(card.left - game.left + x * scale)
        return image[row - 1:row + 2, column - 1:column + 2]

    for slot, color in ((0, YELLOW), (2, CYAN), (4, YELLOW)):
        assert all(near(at(slot, x, y), color) for x, y in ((95, -8), (95, 149), (-3.5, 70), (194.5, 70)))      # 框的四边
    assert near(at(0, 147, 91), YELLOW) and not at(0, 147, 67)[..., 3].any()      # 只有一个标签
    assert near(at(2, 147, 91), CYAN) and not at(2, 147, 67)[..., 3].any()
    assert near(at(4, 147, 91), YELLOW) and near(at(4, 147, 67), CYAN)            # 两个都写，合奏在上面
    for slot in (1, 3):
        card = card_rect(game, slot, 67)
        assert not image[:, card.left - game.left:card.left - game.left + card.width, 3].any()


def test_planned_champions_look_different(overlay):
    """阵容规划器里的英雄只知道买过，不知道还在不在：写“买过”，框是虚线。没买过的不标。"""
    game = Rect(0, 0, 1920, 1080)
    shown = view(game, Kayn="owned", Annie="owned planned", Jhin="planned", Vi="owned planned collab")
    assert [[text for text, _ in tags(card)] for card in shown.cards] == [["已有"], [], ["买过"], [], ["买过", "合奏"]]
    overlay.show_view(shown)
    image = painted(overlay, game)

    def drawn(slot: int) -> float:
        """框的上边有几成画了。"""
        card = card_rect(game, slot, 0)
        return (image[card.top - 8, card.left + 5:card.left + card.width - 5, 3] > 128).mean()

    assert drawn(0) == 1 and drawn(1) == drawn(3) == 0 and all(0.5 < drawn(slot) < 0.8 for slot in (2, 4))


@pytest.mark.parametrize("game", [Rect(0, 0, 1920, 1080), Rect(0, 0, 1280, 720), Rect(0, 0, 3840, 2160)])
def test_marks_leave_the_card_readable(overlay, game):
    """星星和规划器的标记、羁绊、名字和价钱，右上角的解锁标记，都不能挡。"""
    overlay.show_view(view(game, Kayn="owned collab", Draven="owned", Annie="collab", Jhin="owned collab", Vi="owned collab"))
    image, scale = painted(overlay, game), game.height / 1080
    assert image[..., 3].any()
    for slot in range(5):
        card = card_rect(game, slot, 0)
        for x0, y0, x1, y1 in ((4, 0, 60, 32), (4, 32, 143, 112), (0, 113, 191, 146), (150, 0, 191, 32)):
            part = image[round(card.top + y0 * scale) + 1:round(card.top + y1 * scale) - 1, round(card.left + x0 * scale) + 1:round(card.left + x1 * scale) - 1]
            assert not part[..., 3].any(), (slot, x0, y0)


def test_no_marks_no_window(overlay):
    game = Rect(0, 0, 1920, 1080)
    overlay.show_view(view(game, Kayn="owned"))
    assert overlay.isVisible() and overlay.width() < 230 and overlay.height() < 180          # 只有一张牌那么大，不是整个购买框
    for nothing in (view(game), ShopView(game, (), (KAYN,), "看不见"), None):
        overlay.show_view(view(game, Kayn="owned"))
        overlay.show_view(nothing)
        assert not overlay.isVisible() and not overlay.cards


def test_marks_in_the_screenshot_do_not_confuse_it(overlay, snap):
    """平时截图里没有我们自己画的标记（见 vision/screen.py）；万一截到了，也要认得一样，不能一闪一闪的。"""
    pytest.importorskip("rapidocr_onnxruntime", reason="没装文字识别", exc_type=ImportError)
    from tft_helper.vision.ocr import create_engine

    film = Film(ShopPainter(snap), create_engine())
    plain, game = film.painter, film.window.rect

    def with_marks(*args, **kwargs) -> Image.Image:
        overlay.show_view(film.log[-1][1] if film.log else None)
        image = plain(*args, **kwargs).convert("RGBA")
        image.alpha_composite(Image.fromarray(painted(overlay, game)))
        return image.convert("RGB")

    film.painter = with_marks
    film.play(3, *(Card(u) for u in (KAYN, DRAVEN, ANNIE, JHIN, VI)))
    start = film.now
    cards = (Card(SONA, owned=True), Card("DA_Yone19", owned=True, collab=True), Card("DA_Galio19"), Card("DA_Sett19", collab=True),
             Card("DA_Senna19", owned=True))
    film.play(8, *cards)
    assert {tuple(marks(v).items()) for t, v in film.log if t >= start} == \
        {((SONA, "已有合奏"), ("DA_Yone19", "已有合奏"), ("DA_Sett19", "合奏"), ("DA_Senna19", "已有"))}


# ---- “合奏”页 ------------------------------------------------------------------


def test_guide_takes_its_numbers_from_the_data(snap):
    text = guide_html(snap)
    assert "<b>合奏</b>　3 人、5 人各有一档加成" in text and "每【灵光一闪】7次" in text and "/7)" not in text
    assert "第 2 阶段银色" in text
    assert "<b>意外之礼</b>：" in text and "35%" in text
    assert "<b>娑娜</b> 本来就有合奏" in text and "20次" in text
    assert "没有合奏" in guide_html(build_snapshot(raw_data()))


def test_page_lists_what_was_seen(qapp, snap):
    page = CollabPage(IconCache())
    page.set_view(ShopView(note="数据还没下载好"))                       # 数据没来也能显示
    assert "数据还没下载好" in page.note.text() and not page.tiles
    page.set_snapshot(snap)
    page.set_view(ShopView(note="看得见购买框"))
    assert "每局抽一组" in page.note.text() and "看得见购买框" in page.note.text() and not page.tiles
    page.set_view(ShopView(collab=(KAYN, VI), note="看得见购买框"))       # 不知道有哪几组
    assert [t.unit_id for t in page.tiles] == [KAYN, VI] and "2/?" in page.title.text() and "组" not in page.note.text()
    evelynn, zac = "DA_Evelynn19", "DA_Zac19"
    groups = ((KAYN, VI, ANNIE, JHIN, DRAVEN), (KAYN, VI, evelynn, zac, JHIN, DRAVEN))
    page.set_view(ShopView(collab=(KAYN, VI), groups=groups))
    assert "还剩 2 组可能，另外几个是 安妮、烬、德莱文；或者 伊芙琳（要解锁）、扎克（要解锁）、烬、德莱文" in page.note.text()
    page.set_view(ShopView(collab=(KAYN,), groups=groups * 2))
    assert "还剩 4 组可能" in page.note.text() and "安妮" not in page.note.text()
    page.set_view(ShopView(collab=(VI, KAYN), deduced=(ANNIE, JHIN, DRAVEN), groups=groups[:1]))
    assert [t.unit_id for t in page.tiles] == [VI, KAYN, ANNIE, JHIN, DRAVEN] and "5/5" in page.title.text()
    assert "推出来的，还没在购买框里见到：安妮、烬、德莱文" in page.note.text()
    assert "&lt;" not in page.note.text()
    page.set_view(ShopView())                                           # 新的一局
    assert not page.tiles and page.found.isHidden() and "?" not in page.title.text()
    page.close()


# ---- 接到小窗上 ----------------------------------------------------------------


class FakeWorker(ShopWorker):
    """不开线程，记下什么时候开、什么时候停。"""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[str] = []

    def start(self) -> None:
        self.calls.append("start")

    def stop(self, timeout: float = 3.0) -> None:
        self.calls.append("stop")
        self.changed.emit(ShopView())


@pytest.fixture
def desk(qapp, tmp_path):
    """小窗接上购买框标记。desk(...) 可以换设置再来一个。"""
    made = []

    def build(settings: Settings | None = None) -> ShopFeature:
        window = Overlay(DataStore(), on_quit=lambda: None, settings=settings or Settings(tmp_path / "settings.json"))
        made.append(ShopFeature(window, FakeWorker()))
        return made[-1]

    yield build
    for feature in made:
        feature.close()
        feature.window.close()


def test_marks_show_on_the_game_and_the_page(desk, snap):
    feature = desk()
    window, game = feature.window, Rect(0, 0, 1920, 1080)
    assert window.tab_buttons[feature.tab].text() == "合奏" and feature.worker.calls == []
    window.store.loaded.emit(snap)
    assert feature.worker.calls == ["start"] and feature.worker.index.collab == COLLAB
    feature.worker.changed.emit(view(game, Kayn="owned", Annie="collab"))
    assert feature.marks.isVisible() and [c.unit for c in feature.marks.cards] == [KAYN, ANNIE]
    assert window.tab_buttons[feature.tab].text() == "合奏 1/?" and [t.unit_id for t in feature.page.tiles] == [ANNIE]
    feature.worker.changed.emit(replace(view(game), collab=(ANNIE,), cards=()))
    assert not feature.marks.isVisible() and window.tab_buttons[feature.tab].text() == "合奏 1/?"


def test_menu_switch_is_remembered(desk, snap):
    feature = desk()
    window = feature.window
    actions = window.menu.actions()
    assert actions.index(feature.action) == actions.index(window.dev_action) + 1 and feature.action.isChecked()
    window.store.loaded.emit(snap)
    feature.worker.changed.emit(view(Rect(0, 0, 1920, 1080), Kayn="owned"))
    feature.action.trigger()
    assert feature.worker.calls == ["start", "stop"] and not feature.marks.isVisible()
    assert "关掉了" in feature.page.note.text() and window.settings.get(SETTING) is False
    feature.worker.changed.emit(view(Rect(0, 0, 1920, 1080), Kayn="owned"))          # 线程停下以前的最后一眼
    assert not feature.marks.isVisible()
    again = desk()                                                                   # 下次打开还是关着的
    again.window.store.loaded.emit(snap)
    assert not again.action.isChecked() and again.worker.calls == []
    again.action.trigger()
    assert again.worker.calls == ["start"] and again.window.settings.get(SETTING) is True


def test_it_keeps_looking_for_the_live_page(desk, snap):
    """标记关着，“实时”页要用认到的合奏：接着看购买框，只是什么都不画。"""
    feature = desk()
    window = feature.window
    feature.action.trigger()
    feature.want(True)
    assert "start" not in feature.worker.calls                                       # 数据还没下载好
    window.store.loaded.emit(snap)
    assert feature.worker.calls[-1] == "start"
    feature.worker.changed.emit(view(Rect(0, 0, 1920, 1080), Kayn="owned", Annie="collab"))
    assert not feature.marks.isVisible() and "关掉了" in feature.page.note.text() and window.tab_buttons[feature.tab].text() == "合奏"
    before = len(feature.worker.calls)
    feature.want(True)
    assert len(feature.worker.calls) == before
    feature.action.trigger()
    feature.want(False)
    assert "stop" not in feature.worker.calls[before:]                               # 标记开着，还得看
    feature.action.trigger()
    assert feature.worker.calls[-1] == "stop"


def test_switching_on_waits_for_the_data(desk):
    feature = desk(Settings())
    feature.action.trigger()
    feature.action.trigger()
    assert "start" not in feature.worker.calls


def test_worker_thread_looks_until_stopped(qapp, snap):
    seen = view(Rect(0, 0, 1920, 1080), Kayn="owned")

    class Watcher:
        def __init__(self, index) -> None:
            self.index, self.polls, self.closed = index, 0, False

        def poll(self) -> ShopView:
            self.polls += 1
            assert self.index().collab == COLLAB
            return replace(seen, note=str(min(self.polls, 2)))

        def close(self) -> None:
            self.closed = True

    worker = ShopWorker(Watcher)
    worker.set_snapshot(snap)
    got: list[ShopView] = []
    worker.changed.connect(got.append)
    worker.start()
    deadline = time.time() + 5
    while len(got) < 2 and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    watcher = worker.watcher
    worker.stop()
    assert [v.note for v in got] == ["1", "2", ""] and watcher.closed and not worker.running
