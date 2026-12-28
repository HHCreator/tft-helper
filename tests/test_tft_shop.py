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
OLAF, ZIGGS, BRAUM, ZERI = (Card(f"DA_{n}19") for n in ("Olaf", "Ziggs", "Braum", "Zeri"))
PLAIN = (KAYN, DRAVEN, ANNIE, JHIN, VI)
OTHERS = (YONE, GALIO, SETT, LUX, SENNA)
# 假的合奏组：瑟提、加里奥在前两组里都有，ELSE 里的哪组都没有
ELSE = (DRAVEN, ANNIE, OLAF, ZIGGS, BRAUM)
GROUPS = """
Sett, Karthus, Galio, Yone, Vi
Sett, Lux, Galio, Jhin, Vladimir, Rell
Kayn, Lux, Senna, Yone, Zeri
"""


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


@pytest.fixture
def film_without_stage(snap, engine):
    """同上，但是回合数一直看不清。"""
    return ready(Film(ShopPainter(snap), engine), stage="")


def ready(film: Film, **paint) -> Film:
    assert film.play(3, *PLAIN, **paint).shown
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
@pytest.mark.parametrize("size", [(1920, 1080), (1280, 720)])
def test_chinese_client(snap, engine, size):
    film = Film(ShopPainter(snap, lang="zh", bar_dx=67, size=size), engine)
    assert ready(film).play(1, *PLAIN).unknown == 0                  # 烬、蔚：只有一个字的名字，烬字模型还不认识
    view = film.play(2, collab(owned(YONE)), owned(GALIO), collab(SETT), LUX, SENNA)
    assert marks(view) == {YONE.unit: "已有合奏", GALIO.unit: "已有", SETT.unit: "合奏"}
    assert marks(film.play(2, KAYN, owned(JHIN), ANNIE, DRAVEN, collab(VI))) == {JHIN.unit: "已有", VI.unit: "合奏"}


def test_marks_come_fast_and_stay_while_the_card_blinks(film):
    start = film.now
    film.play(9, owned(YONE), GALIO, collab(SETT), LUX, SENNA)
    seen = [marks(view) for t, view in film.log if t >= start]
    assert len(seen) > 40 and all(m == {YONE.unit: "已有", SETT.unit: "合奏"} for m in seen)      # 第一眼就标上，暗下去的那一秒多也还标着


def test_first_seen_at_the_end_of_a_blink(film):
    """第一眼正好赶上泛白的尾巴，后面要暗一秒多：也一直标着。"""
    start = film.now
    film.play(6, owned(YONE), *OTHERS[1:], phase=1.6)
    assert all(marks(view) == {YONE.unit: "已有"} for t, view in film.log if t >= start)


def test_mark_goes_away_after_selling(film):
    film.play(2, owned(YONE), *OTHERS[1:])
    start = film.now
    assert not marks(film.play(6, *OTHERS))
    gone = next(t for t, view in film.log if t > start and not view.marked) - start
    assert 1.5 < gone < 3.1


def test_buying_makes_the_others_like_it_owned(film):
    view = film.play(2, YONE, YONE, GALIO, SETT, LUX)
    assert not marks(view)
    view = film.play(2, None, owned(YONE), GALIO, SETT, LUX)
    assert [(c.slot, c.owned) for c in view.cards] == [(1, True), (2, False), (3, False), (4, False)]


def test_light_over_the_name(film):
    """名字被白光、鼠标挡住一会儿：还是那张牌，标记不能跟着闪。挡久了就不知道是谁了。"""
    cards = (owned(YONE), GALIO, collab(SETT), LUX, SENNA)
    before = marks(film.play(2, *cards))
    start = film.now
    for slot in (0, 2):
        film.play(0.6, *cards, glare=slot)
        film.play(0.4, *cards)
    assert all(marks(view) == before for t, view in film.log if t >= start)
    view = film.play(2, *cards, glare=0)
    assert view.unknown == 1 and marks(view) == {SETT.unit: "合奏"}
    reads = film.watcher.reads
    film.play(5, *cards, glare=0)
    assert film.watcher.reads - reads <= 6                           # 一直认不出来的，一秒才再认一次


def test_buying_and_rolling_right_away(film):
    """买完马上刷新，只来得及看到一眼空格：也算买过。空的时候被别的画面挡住一眼，不算没了。"""
    film.play(1, planned(YONE), GALIO, SETT, LUX, SENNA)
    film.play(0.2, None, GALIO, SETT, LUX, SENNA)
    film.play(1, *PLAIN)
    assert [unit for _, unit in film.watcher.bought] == [YONE.unit]
    assert marks(film.play(2, planned(YONE), GALIO, owned(SETT), LUX, SENNA)) == {YONE.unit: "买过", SETT.unit: "已有"}
    film.play(0.2, planned(YONE), GALIO, None, LUX, SENNA)
    assert marks(film.play(0.2, planned(YONE), GALIO, owned(SETT), LUX, SENNA)) == {YONE.unit: "买过", SETT.unit: "已有"}
    assert len(film.watcher.bought) == 1


def test_planned_champion_counts_only_after_buying_it(film):
    """阵容规划器里的英雄没有也泛白：没买过不标；买过以后再出现就标“买过”（后来卖没卖掉，牌上看不出来）。"""
    assert not marks(film.play(5, planned(YONE), GALIO, SETT, LUX, SENNA))
    film.play(1, None, GALIO, SETT, LUX, SENNA)
    assert not marks(film.play(1, *PLAIN))
    assert marks(film.play(2, planned(YONE), GALIO, planned(SETT), LUX, SENNA)) == {YONE.unit: "买过"}


@pytest.mark.parametrize("mouse", [None, 0])
def test_dragging_a_card_out_and_putting_it_back(film, mouse):
    """把牌拖出来又放回去：格子空了一会儿，不是买走。放回去时鼠标还挡着它，也一样。"""
    cards = (planned(YONE), GALIO, SETT, LUX, SENNA)
    film.play(1, *cards)
    film.play(1, None, *cards[1:])
    assert [unit for _, unit in film.watcher.bought] == [YONE.unit]
    assert not marks(film.play(1, *cards, glare=mouse)) and not marks(film.play(2, *cards))
    assert film.watcher.bought == [] and not film.watcher._game.had
    film.play(1, None, *cards[1:], mouse=0)                                           # 鼠标停在空格子上，不是放回去
    film.play(1, None, *cards[1:])
    film.play(1, *PLAIN)
    assert marks(film.play(1, *cards)) == {YONE.unit: "买过"}


def test_planned_champion_with_two_copies(film):
    """规划器里的英雄正好有两张时，绿方块换成两颗银星：那时泛白就是有。后来卖掉一张，绿方块回来了，也还记着。"""
    assert marks(film.play(2, replace(planned(YONE), pair=True), GALIO, SETT, LUX, SENNA)) == {YONE.unit: "已有"}
    film.play(1, *PLAIN)
    assert marks(film.play(2, planned(YONE), GALIO, planned(SETT), LUX, SENNA)) == {YONE.unit: "买过"}
    film.play(1, *PLAIN)
    film.play(3, owned(LUX), GALIO, SETT, KAYN, SENNA)                                # 不在规划器里的，看得出卖掉了
    film.play(3, LUX, GALIO, SETT, KAYN, SENNA)
    assert marks(film.play(2, planned(YONE), GALIO, SETT, planned(LUX), SENNA)) == {YONE.unit: "买过"}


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
    for paint in ({}, {"on_icon": (1, 0), "icon_white": True}, {"mouse": 3}):         # 鼠标正好像个图标、挡住一格的颜色，也一样
        covered = film.play(1, *cards, selling=True, **paint)
        assert not covered.shown and not covered.cards and covered.collab == (SETT.unit,)
    assert covered.next_poll == S.POLL_S < film.play(1, *cards, away=True).next_poll      # 盖住只是一会儿，接着快快地看
    assert marks(film.play(0.2, *cards)) == before                   # 放开手马上就回来


def test_a_shop_full_of_one_cost_champions(film):
    """五张都是 1 费的：名字条的颜色和“出售”那一条差不多，不能当成盖住了。"""
    cards = (KAYN, OLAF, owned(SETT), ZIGGS, owned(SETT))
    start = film.now
    film.play(5, *cards)
    for view in [view for t, view in film.log if t >= start]:
        assert [(c.unit, c.owned) for c in view.cards] == [(c.unit, c.owned) for c in cards]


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
    film.play(1, *PLAIN)
    start = film.now
    film.play(3, YONE, GALIO, SETT, LUX, SENNA, mouse=2, pointer=(53, 54, 66))       # 鼠标的颜色正好像是名字条亮了
    assert not any(view.marked for t, view in film.log if t >= start)


@pytest.mark.parametrize("row", [0, 1, 2])
def test_mouse_on_a_trait_icon(film, row):
    """鼠标停在图标上，行数就数错了：写着合奏的牌还标着，这一局的合奏也不跟着变。"""
    cards = (YONE, GALIO, collab(SETT), LUX, SENNA)
    film.play(2, *cards)
    start = film.now
    film.play(3, *cards, on_icon=(2, row))
    film.play(3, *cards, on_icon=(4, row), icon_white=True)
    assert all(marks(view) == {SETT.unit: "合奏"} and view.collab == (SETT.unit,) for t, view in film.log if t >= start)


def test_sona_always_has_collab(film):
    """娑娜 7 费，名字条的颜色一直在流动：没有她时不能看成泛白，有她时也要一直标着。"""
    start = film.now
    view = film.play(7, Card(SONA), GALIO, SETT, LUX, SENNA)
    assert {tuple(marks(v).items()) for t, v in film.log if t >= start and v.cards} == {((SONA, "合奏"),)}
    assert view.collab == ()                                         # 不占那五个
    film.play(1, *PLAIN)
    start = film.now
    film.play(7, Card(SONA, owned=True), GALIO, SETT, LUX, SENNA)
    assert {tuple(marks(v).items()) for t, v in film.log if t >= start} == {((SONA, "已有合奏"),)}


def test_next_game_starts_over(film):
    assert film.play(3, YONE, GALIO, collab(SETT), LUX, SENNA, stage="4-2").collab == (SETT.unit,)
    film.play(3, YONE, GALIO, SETT, LUX, SENNA, stage="5-1", away=True)
    view = film.play(4, YONE, GALIO, SETT, LUX, collab(SENNA), stage="1-2")
    assert view.collab == (SENNA.unit,) and marks(view) == {SENNA.unit: "合奏"}


def test_next_game_is_noticed_without_the_stage(film_without_stage):
    """回合数看不清时：有两张牌和前面的对不上，就是换了一局。对不上的那张牌，一眼都不标。"""
    film = film_without_stage
    assert len(film.play(2, collab(YONE), GALIO, collab(SETT), LUX, SENNA, stage="").collab) == 2
    start = film.now
    view = film.play(1.4, KAYN, YONE, DRAVEN, ANNIE, JHIN, stage="")
    assert view.collab == (YONE.unit, SETT.unit) and not any(view.marked for t, view in film.log if t >= start)
    film.watcher._game.had.add(LUX.unit)
    assert film.play(3, SETT, collab(GALIO), YONE, LUX, SENNA, stage="").collab == (GALIO.unit,)
    assert not film.watcher._game.had


def test_one_wrong_look_does_not_start_over(film):
    """回合数没往回走，就还是同一局：见过写着合奏的，要有两张牌都没有，才当是看错了。别的都留着。"""
    film.play(2, collab(YONE), GALIO, collab(SETT), LUX, collab(SENNA), stage="4-2")
    film.watcher._game.had.add(LUX.unit)
    view = film.play(3, SETT, KAYN, YONE, ZERI, collab(SENNA), stage="4-3")
    assert len(view.collab) == 3 and marks(view) == {SENNA.unit: "合奏"}
    film.play(1, *PLAIN, stage="4-3")
    assert film.play(3, YONE, KAYN, SETT, ZERI, collab(SENNA), stage="4-3").collab == (SENNA.unit,)
    assert film.watcher._game.had == {LUX.unit}


def test_the_same_card_after_a_long_break(film):
    """好一会儿没看见商店，也许已经是新的一局：同一格还是那个英雄，也重新看它有没有合奏。"""
    cards = (collab(YONE), GALIO, SETT, LUX, SENNA)
    film.play(2, *cards)
    film.play(S.BREAK_S + 1, *cards, away=True)
    assert marks(film.play(0.2, *cards)) == {YONE.unit: "合奏"}
    film.play(S.BREAK_S + 1, *cards, away=True)
    assert not marks(film.play(0.2, YONE, *cards[1:], stage="1-2"))


def test_too_many_collabs_mean_a_new_game_without_the_stage(snap, engine):
    """一局最多六个：回合数看不清时，再多出来两个就是换了一局。"""
    film, six = Film(ShopPainter(snap), engine), (*OTHERS, KAYN)
    film.play(2, *(collab(c) for c in OTHERS), stage="")
    assert film.play(2, collab(KAYN), None, None, ZERI, OLAF, stage="").collab == tuple(c.unit for c in six)
    assert len(film.play(2, collab(DRAVEN), None, None, ZERI, OLAF, stage="").collab) == 7
    assert film.play(2, collab(BRAUM), None, None, ZERI, OLAF, stage="").collab == (BRAUM.unit,)


def test_too_many_collabs_in_the_same_game(snap, engine):
    """回合数没往回走时，多出来一个不清空：字看不清、靠猜的那个让出来；都看清楚了就都留着。"""
    film, guess, rest = Film(ShopPainter(snap), engine), replace(collab(YONE), smudge=True), (GALIO, SETT, LUX, SENNA, KAYN)
    film.play(3, None, None, OLAF, ZIGGS, BRAUM)
    assert film.play(0.6, guess, None, OLAF, ZIGGS, BRAUM).collab == ()
    assert film.play(2, guess, None, OLAF, ZIGGS, BRAUM).collab == (YONE.unit,)
    assert film.play(2, *(collab(c) for c in rest)).collab == (YONE.unit, *(c.unit for c in rest))
    assert film.play(2, OLAF, collab(DRAVEN), None, None, ZERI).collab == tuple(c.unit for c in (*rest, DRAVEN))
    assert film.play(3, guess, OLAF, None, None, ZERI).collab == tuple(c.unit for c in (*rest, DRAVEN))      # 满了以后，猜的不挤进来
    assert film.play(2, OLAF, collab(VI), None, None, ZERI).collab == tuple(c.unit for c in (*rest, DRAVEN, VI))


def test_the_whole_group_is_deduced(snap, engine):
    """见过一个合奏棋子、另一组里有一个没有合奏：剩下那组还没见过的也都知道了，一出现就标。"""
    film = Film(ShopPainter(snap), engine, GROUPS)
    assert film.play(3, *ELSE).groups == ()                               # 一个都还没见过时不猜
    view = film.play(0.2, collab(SETT), LUX, *ELSE[:3])
    assert view.collab == (SETT.unit,) and view.deduced == ()
    assert [len(g) for g in view.groups] == [5, 6]                        # 拉克丝还没看准
    view = film.play(2, collab(SETT), LUX, *ELSE[:3])
    assert view.collab == (SETT.unit,) and view.deduced == ("DA_Karthus19", GALIO.unit, YONE.unit, VI.unit)
    assert view.groups == ((SETT.unit, *view.deduced),)
    assert film.play(1, away=True).deduced == view.deduced                # 看不见购买框的时候也还说着
    view = film.play(0.2, collab(YONE), collab(GALIO), *ELSE[:3])
    assert marks(view) == {YONE.unit: "合奏", GALIO.unit: "合奏"}
    assert view.collab == (SETT.unit, YONE.unit, GALIO.unit) and view.deduced == ("DA_Karthus19", VI.unit)


def test_only_clear_ones_are_used_to_deduce(snap, engine):
    """多出来的那行字看不清：先当它是合奏，但不拿来推整组；后来看清楚了再推。"""
    film = Film(ShopPainter(snap), engine, GROUPS)
    film.play(3, *ELSE)
    view = film.play(3, replace(collab(YONE), smudge=True), *ELSE[:4])
    assert marks(view) == {YONE.unit: "合奏"} and view.collab == (YONE.unit,) and view.groups == ()
    view = film.play(1.2, collab(YONE), *ELSE[:4])
    assert view.collab == (YONE.unit,) and len(view.groups) == 2


def test_a_wrong_deduction_corrects_itself(snap, engine):
    """推出来的英雄，牌上却没有合奏：一眼都不标，这一组也不再认定。"""
    film = Film(ShopPainter(snap), engine, GROUPS)
    film.play(3, *ELSE)
    assert YONE.unit in film.play(2, collab(SETT), LUX, *ELSE[:3]).deduced
    start = film.now
    view = film.play(2, YONE, *ELSE[:4])
    assert not any(view.marked for t, view in film.log if t >= start)
    assert view.collab == (SETT.unit,) and view.deduced == () and len(view.groups) == 2
    assert VI.unit in film.play(0.2, collab(YONE), *ELSE[:4]).deduced     # 原来是看漏了


class Misreader:
    """有时候会读错字的文字识别：wrong 是 原来的字 → 读成什么。"""

    def __init__(self, engine) -> None:
        self.engine, self.wrong = engine, {}

    def read_rows(self, crops):
        return [(self.wrong.get(text.strip(), text), score) for text, score in self.engine.read_rows(crops)]


def test_a_misread_name_does_not_change_the_group(snap, engine):
    """画面糊了一眼，名字读错几个字，认成了同一费的别人：这张牌照样标，但不拿来推；下一眼再认一次就改过来了。"""
    reader = Misreader(engine)
    film = Film(ShopPainter(snap), reader, GROUPS)
    film.play(3, *ELSE)
    before = film.play(2, collab(SETT), LUX, *ELSE[:3])
    reader.wrong = {"Yone": "Jhjn"}
    assert film.watcher._index().unit("Jhjn", 4).id == JHIN.unit
    view = film.play(0.2, collab(YONE), GALIO, *ELSE[:3])
    assert marks(view) == {JHIN.unit: "合奏"} and (view.collab, view.groups) == (before.collab, before.groups)
    reader.wrong = {}
    view = film.play(0.2, collab(YONE), GALIO, *ELSE[:3])
    assert marks(view) == {YONE.unit: "合奏"} and view.collab == (SETT.unit, YONE.unit)


def test_a_new_shop_with_blurred_names(snap, engine):
    """刷新时画面糊了，五个名字都没认准：也知道是换了一批，不当成还是原来的牌。"""
    reader = Misreader(engine)
    film = ready(Film(ShopPainter(snap), reader))
    reader.wrong = {"Yone": "Yome", "Galio": "Gaiio", "Sett": "Seti", "Lux": "Lix", "Senna": "Senma"}
    view = film.play(0.2, owned(YONE), *OTHERS[1:])
    assert [c.unit for c in view.cards] == [c.unit for c in OTHERS] and marks(view) == {YONE.unit: "已有"}


@pytest.mark.parametrize("stage", ["3-2", ""])
def test_collabs_from_different_groups(snap, engine, stage):
    """两个合奏棋子凑不成一组：不猜是哪组了，见过的都留着。回合数看不清时，对不上两次就是换了一局。"""
    film = Film(ShopPainter(snap), engine, GROUPS)
    film.play(3, *ELSE, stage=stage)
    assert len(film.play(1, collab(SETT), *ELSE[:4], stage=stage).groups) == 2
    view = film.play(1, collab(SENNA), *ELSE[:4], stage=stage)
    assert view.collab == (SETT.unit, SENNA.unit) and view.groups == view.deduced == ()
    view = film.play(1, collab(KAYN), *ELSE[:4], stage=stage)
    assert view.collab == (SETT.unit, SENNA.unit, KAYN.unit) and view.groups == ()
    if stage:                                                             # 第三组见过三个了，瑟提是看错了
        view = film.play(1, collab(ZERI), *ELSE[:4], stage=stage)
        assert view.collab == (SENNA.unit, KAYN.unit, ZERI.unit) and view.deduced == (LUX.unit, YONE.unit)


def test_which_groups_are_likely(snap):
    index = S.ShopIndex(snap, {COLLAB: GROUPS + "Sett, 没有这个英雄, Vi\n"})
    first, second, third = index.groups                                   # 有不认识的英雄的那组不算

    def likely(has=(), has_not=()):
        return index.likely({c.unit: n * points for cards, points in ((has, S.HAS), (has_not, S.HAS_NOT)) for c, n in cards})

    assert likely() == likely(has_not=[(LUX, 1)]) == []                   # 一个有的都没见过
    assert likely([(SETT, 1)]) == [first, second] and likely([(SETT, 1)], [(LUX, 1)]) == [first]
    assert likely([(SETT, 1)], [(LUX, 1), (YONE, 1)]) == [first, second]  # 各有一个对不上
    assert likely([(SETT, 1)], [(LUX, 1), (YONE, 1), (JHIN, 1)]) == [first]
    assert likely([(SETT, 1)], [(LUX, 2), (YONE, 2)]) == []               # 哪组都不像
    assert likely([(SETT, 1), (ZERI, 1)]) == likely([(SETT, 3), (GALIO, 1), (ZERI, 1)]) == []      # 凑不成一组：多半是表过时了
    assert likely([(SETT, 1), (GALIO, 1), (VI, 1), (ZERI, 1)]) == [first]                          # 见过三个对得上的，是泽丽看错了
    assert likely([(SETT, 1), (GALIO, 1), (VI, 1), (ZERI, 2)]) == []


def test_the_group_table():
    """抄来的表：四十组，都不一样，五个或者六个一组。"""
    lines = [tuple(name.strip() for name in line.split(",")) for line in S.GROUPS[COLLAB].strip().splitlines()]
    assert len({frozenset(line) for line in lines}) == len(lines) == 40
    assert all(len(set(line)) == len(line) in (5, 6) for line in lines) and "Sona" not in {name for line in lines for name in line}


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

    def unit(text, cost):
        found = index.unit(text, cost)
        return found.id if found else ""

    assert unit("Renata Glasc", 2) == unit("烈娜塔·戈拉斯克", 2) == "DA_RenataGlasc19"
    assert unit("Yone", 1) == YONE.unit                              # 一字不差时信名字，不信颜色
    assert unit("Yome", 1) == "" and unit("Yome", 4) == YONE.unit
    assert unit("Yome", None) == "" and unit("", 4) == ""
    # 模型不认识“烬”，读出来是别的火字旁的字；别的费用、别的字都不能这么猜
    assert {unit(text, 4) for text in ("烟", "烧", "焗", "炉", "煜.", "Jhin")} == {unit("爆", None)} == {JHIN.unit}
    assert unit("烟", 5) == unit("罗", 4) == unit("烟火", 4) == "" and unit("蔚", 5) == VI.unit
    # 差得多的不算认准；总读成别的字的“烬”、漏了一个字母的算
    assert [index.unit(text, 4).score >= S.SURE_NAME for text in ("Yome", "Jhjn", "烟", "Yone")] == [False, False, True, True]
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
