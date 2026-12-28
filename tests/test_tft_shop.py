"""开发者功能：购买框里哪张牌是合奏棋子、哪张是已经有的（dev/shop.py）。画面全是画出来的，见 shop_fake.py。"""

from __future__ import annotations

import pytest

pytest.importorskip("rapidocr_onnxruntime", reason="没装文字识别", exc_type=ImportError)

from pick_fake import cjk_font  # noqa: E402
from shop_fake import COLLAB, SONA, Card, Film, ShopPainter, collab_snapshot, marks, replace  # noqa: E402
from tft_fake import raw_data  # noqa: E402
from tft_helper.data.snapshot import build_snapshot  # noqa: E402
from tft_helper.dev import shop as S  # noqa: E402
from tft_helper.vision.ocr import create_engine  # noqa: E402
from tft_helper.vision.screen import CLIENT_LEAGUE, GameWindow, Rect  # noqa: E402

KAYN, DRAVEN, ANNIE, JHIN, VI = (Card(f"DA_{n}19") for n in ("Kayn", "Draven", "Annie", "Jhin", "Vi"))
YONE, GALIO, SETT, LUX, SENNA = (Card(f"DA_{n}19") for n in ("Yone", "Galio", "Sett", "Lux", "Senna"))
PLAIN = (KAYN, DRAVEN, ANNIE, JHIN, VI)
OTHERS = (YONE, GALIO, SETT, LUX, SENNA)


def owned(card: Card) -> Card:
    return replace(card, owned=True)


def collab(card: Card) -> Card:
    return replace(card, collab=True)


def planned(card: Card) -> Card:
    return replace(card, planned=True)


@pytest.fixture(scope="session")
def snap():
    return collab_snapshot()


@pytest.fixture(scope="session")
def engine():
    return create_engine()


@pytest.fixture
def film(snap, engine):
    """英文客户端、1080p，购买框的位置已经对准了。"""
    return ready(Film(ShopPainter(snap), engine))


def ready(film: Film) -> Film:
    assert film.play(3, *PLAIN).shown
    return film


def test_marks_collab_and_owned_cards(film):
    view = film.play(2, collab(owned(YONE)), owned(GALIO), collab(SETT), LUX, replace(SENNA, grey=True))
    assert marks(view) == {YONE.unit: "已有合奏", GALIO.unit: "已有", SETT.unit: "合奏"}
    assert view.collab == (YONE.unit, SETT.unit) and view.unknown == 0
    assert [c.rect for c in view.cards][:2] == [Rect(483, 928, 191, 146), Rect(685, 928, 191, 146)]


@pytest.mark.parametrize("size, bar_dx", [((1280, 720), 0), ((2560, 1440), 0), ((3440, 1440), 67), ((1904, 1041), 0)])
def test_other_window_sizes(snap, engine, size, bar_dx):
    film = ready(Film(ShopPainter(snap, size=size, bar_dx=bar_dx), engine))
    view = film.play(2, collab(owned(YONE)), owned(GALIO), collab(SETT), LUX, SENNA)
    assert marks(view) == {YONE.unit: "已有合奏", GALIO.unit: "已有", SETT.unit: "合奏"}
    scale = size[1] / 1080
    assert abs(view.cards[0].rect.left - (size[0] / 2 + (483 + bar_dx - 960) * scale)) <= 1.5
    assert view.cards[0].rect.width == round(191 * scale)


@pytest.mark.skipif(cjk_font() is None, reason="没有中文字体")
def test_chinese_client(snap, engine):
    film = ready(Film(ShopPainter(snap, lang="zh", bar_dx=67), engine))
    view = film.play(2, collab(owned(YONE)), owned(GALIO), collab(SETT), LUX, SENNA)
    assert marks(view) == {YONE.unit: "已有合奏", GALIO.unit: "已有", SETT.unit: "合奏"}


def test_marks_come_fast_and_stay_while_the_card_blinks(film):
    start = film.now
    film.play(9, owned(YONE), GALIO, collab(SETT), LUX, SENNA)
    seen = [(t - start, marks(view)) for t, view in film.log if t >= start]
    assert next(t for t, m in seen if YONE.unit in m) <= 0.61
    assert next(t for t, m in seen if SETT.unit in m) <= 0.61
    assert all(YONE.unit in m for t, m in seen if t > 0.61)          # 暗下去的那一秒多也还标着


def test_mark_goes_away_after_selling(film):
    film.play(2, owned(YONE), *OTHERS[1:])
    start = film.now
    assert not marks(film.play(6, *OTHERS))
    gone = next(t for t, view in film.log if t > start and not view.marked) - start
    assert 1.5 < gone < 4.5


def test_buying_makes_the_others_like_it_owned(film):
    view = film.play(2, YONE, YONE, GALIO, SETT, LUX)
    assert not marks(view)
    view = film.play(2, None, owned(YONE), GALIO, SETT, LUX)
    assert [(c.slot, c.owned) for c in view.cards] == [(1, True), (2, False), (3, False), (4, False)]


def test_planned_champion_counts_only_after_buying_it(film):
    """阵容规划器里的英雄没有也泛白：没买过不标；买过以后再出现就标。"""
    assert not marks(film.play(5, planned(YONE), GALIO, SETT, LUX, SENNA))
    film.play(1, None, GALIO, SETT, LUX, SENNA)
    assert not marks(film.play(1, *PLAIN))
    assert marks(film.play(2, planned(YONE), GALIO, planned(SETT), LUX, SENNA)) == {YONE.unit: "已有"}


def test_a_new_shop_is_not_a_purchase(film):
    """刷新时一批全换，或者整条都空了：都不算买过。"""
    film.play(2, planned(YONE), GALIO, SETT, LUX, SENNA)
    film.play(1, None, None, None, None, None)
    assert not marks(film.play(2, planned(YONE), GALIO, SETT, LUX, SENNA))
    film.play(1, *PLAIN)
    assert not marks(film.play(2, planned(YONE), GALIO, SETT, LUX, SENNA))


def test_selling_covers_the_shop(film):
    cards = (owned(YONE), GALIO, collab(SETT), LUX, SENNA)
    before = marks(film.play(2, *cards))
    covered = film.play(2, *cards, selling=True)
    assert not covered.shown and not covered.cards and covered.collab == (SETT.unit,)
    assert covered.next_poll == S.POLL_S < film.play(1, *cards, away=True).next_poll      # 盖住只是一会儿，接着快快地看
    assert marks(film.play(0.2, *cards)) == before                   # 放开手马上就回来


def test_hidden_while_looking_at_someone_else(film):
    film.play(2, *OTHERS)
    view = film.play(1, *OTHERS, away=True)
    assert not view.shown and view.note == S.NOTE_HIDDEN


def test_bright_spot_is_not_a_trait(film):
    """画上正好有个亮点，看着多了一行：最下面那行写的还是它本来的羁绊，不算合奏。"""
    assert not marks(film.play(3, YONE, GALIO, replace(SETT, spot=True), LUX, SENNA))


def test_mouse_on_the_name_strip(film):
    """鼠标挡住了看亮度的那一小块：没有的不能标成已有，有的还标着。"""
    assert not marks(film.play(5, *OTHERS, mouse=2))
    film.play(1, *PLAIN)
    film.play(1, YONE, GALIO, owned(SETT), LUX, SENNA)
    assert marks(film.play(5, YONE, GALIO, owned(SETT), LUX, SENNA, mouse=2)) == {SETT.unit: "已有"}


def test_known_collab_is_marked_at_once(film):
    film.play(2, YONE, GALIO, collab(SETT), LUX, SENNA)
    film.play(1, *PLAIN)
    assert marks(film.play(0.2, collab(SETT), GALIO, YONE, LUX, SENNA)) == {SETT.unit: "合奏"}


def test_sona_always_has_collab(film):
    """娑娜 7 费，名字条的颜色一直在流动：没有她时不能看成泛白，有她时也要一直标着。"""
    start = film.now
    view = film.play(7, Card(SONA), GALIO, SETT, LUX, SENNA)
    assert {tuple(marks(v).items()) for t, v in film.log if t >= start and v.cards} == {((SONA, "合奏"),)}
    assert view.collab == ()                                         # 不占那五个
    film.play(1, *PLAIN)
    start = film.now
    film.play(7, Card(SONA, owned=True), GALIO, SETT, LUX, SENNA)
    assert {tuple(marks(v).items()) for t, v in film.log if t > start + 0.61} == {((SONA, "已有合奏"),)}


def test_next_game_starts_over(film):
    assert film.play(3, YONE, GALIO, collab(SETT), LUX, SENNA, stage="4-2").collab == (SETT.unit,)
    film.play(3, YONE, GALIO, SETT, LUX, SENNA, stage="5-1", away=True)
    view = film.play(4, YONE, GALIO, SETT, LUX, collab(SENNA), stage="1-2")
    assert view.collab == (SENNA.unit,) and marks(view) == {SENNA.unit: "合奏"}


def test_next_game_is_noticed_without_the_stage(film):
    """回合数看不清时：记着的合奏棋子有两个对不上，就是换了一局。"""
    assert len(film.play(2, collab(YONE), GALIO, collab(SETT), LUX, SENNA, stage="").collab) == 2
    assert marks(film.play(0.6, YONE, KAYN, DRAVEN, ANNIE, JHIN, stage="")) == {YONE.unit: "合奏"}
    assert film.play(3, YONE, collab(GALIO), SETT, LUX, SENNA, stage="").collab == (GALIO.unit,)


def test_sixth_collab_means_a_new_game(film):
    five = film.play(2, *(collab(c) for c in OTHERS), stage="")
    assert set(five.collab) == {c.unit for c in OTHERS}
    assert film.play(2, collab(KAYN), DRAVEN, ANNIE, JHIN, VI, stage="").collab == (KAYN.unit,)


def test_season_without_collab(engine):
    raw = raw_data()
    film = Film(ShopPainter(build_snapshot(raw)), engine)
    view = ready(film).play(2, owned(YONE), GALIO, replace(SETT, spot=True), LUX, SENNA)
    assert marks(view) == {YONE.unit: "已有"} and view.collab == ()


def test_does_not_look_when_it_should_not(film):
    game = film.window
    for window, note in ((None, S.NOTE_NO_WINDOW), (replace(game, foreground=False), S.NOTE_BACKGROUND),
                         (replace(game, client=CLIENT_LEAGUE), S.NOTE_OLD_CLIENT), (GameWindow(Rect(0, 0, 1000, 600), True), S.NOTE_SMALL)):
        film.window, film.image = window, None                       # 截图会出错
        view = film.watcher.poll()
        assert view.note == note and not view.cards and not view.shown


def test_forgets_the_game_when_the_window_is_gone(film):
    film.play(2, YONE, GALIO, collab(SETT), LUX, SENNA)
    game, film.window = film.window, None
    assert film.watcher.poll().collab == (SETT.unit,)                # 刚不见，也许马上就回来
    film.now += S.RELEASE_S
    assert film.watcher.poll().collab == ()
    film.window = game
    assert marks(film.play(2, YONE, GALIO, collab(SETT), LUX, SENNA)) == {SETT.unit: "合奏"}


def test_grab_failure_and_black_screen(film):
    grab, film.grab = film.grab, lambda rect: (_ for _ in ()).throw(OSError("锁屏了"))
    assert film.watcher.poll().note == "截图失败：锁屏了"
    film.grab = lambda rect: grab(rect).point(lambda v: 0)
    film.now += 10
    assert film.watcher.poll().note == S.NOTE_BLANK
    film.grab = grab
    assert film.play(1, *OTHERS).shown


def test_names_and_the_lowest_row(snap):
    index = S.ShopIndex(snap)
    assert index.unit("Renata Glasc", 2) == index.unit("烈娜塔·戈拉斯克", 2) == "DA_RenataGlasc19"
    assert index.unit("Yone", 1) == YONE.unit                        # 一字不差时信名字，不信颜色
    assert index.unit("Yome", 1) == "" and index.unit("Yome", 4) == YONE.unit
    assert index.unit("Yome", None) == "" and index.unit("", 4) == ""
    assert index.rows[KAYN.unit] == 2 and index.rows[ANNIE.unit] == 3
    assert index.collab == COLLAB and index.always == {SONA}
    # 录像上读错过一两个字的样子；凯隐自己的羁绊，读错一个字也不算；别的羁绊要读得清清楚楚才说不是
    said = {True: ("合奏", "合泰", "Collab", "Collabi"), False: ("舞者", "舞昔", "Slayer", "古典乐", "Classical"), None: ("看不清", "")}
    assert all(index.says_collab(KAYN.unit, text) is answer for answer, texts in said.items() for text in texts)


@pytest.mark.parametrize("stage, expected", [("1-3", 1), ("2-1", 2), ("4-7", 4), ("", None)])
def test_reads_the_stage(snap, engine, stage, expected):
    painter = ShopPainter(snap)
    shot = S.take(lambda r: painter(PLAIN, stage=stage).crop((r.left, r.top, r.left + r.width, r.top + r.height)), Rect(0, 0, 1920, 1080),
                  S.Box(S.STAGE.x0, S.STAGE.y0, S.STAGE_ONE.x1, S.STAGE.y1))
    assert S.read_stage(engine, shot) == expected
