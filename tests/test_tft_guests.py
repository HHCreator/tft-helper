"""另外推荐开史密奇、吃合奏（dev/guests.py、dev/collab.py）。局面是编的；合奏的四十组和说明用 shop_fake 里抄的那几样。"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from shop_fake import COLLAB, SONA, collab_snapshot
from test_tft_coach import scene
from test_tft_lineup import Table, route
from test_tft_lineup import snap as few  # noqa: F401
from test_vod_game import Log
from tft_fake import ASHE, DRAVEN, QIYANA, THRESH, details  # noqa: F401
from tft_helper.data.models import Trait
from tft_helper.dev import guests as G
from tft_helper.dev.coach import Coach
from tft_helper.dev.collab import Band, Met, find_band, groups_of, joined
from tft_helper.dev.guests import Guests, added
from tft_helper.dev.lineup import Opening, Stand, Swap
from tft_helper.dev.routes import Capped, Planner
from tft_helper.dev.smeech import SMEECH, Nine
from tft_helper.vod.board import BoardGuess, TraitCount, TraitPanel, TraitTable
from tft_helper.vod.game import Round
from vod_fake import unit, units

BAND = "Kennen Karthus Renekton Draven Yone"             # 四十组里的一组
OTHERS = "Kayn Varus Illaoi Karthus Tibbers Graves"      # 卡尔萨斯在两组里


@pytest.fixture(scope="module")
def snap():
    return collab_snapshot()


@pytest.fixture(scope="module")
def planner(snap, details):  # noqa: F811
    return Planner(snap, details)


# ---- 这一局是哪几个 --------------------------------------------------------------


def test_the_groups_are_matched_by_name_or_by_id(snap):
    """离线的工具没有英文名单，照编号认出来的一样。"""
    assert frozenset(units(BAND)) in groups_of(snap) and frozenset(units("Katarina Lux Renekton Evelynn KSante Rell")) in groups_of(snap)
    assert set(groups_of(replace(snap, en_names={}))) == set(groups_of(snap)) and groups_of(snap, {}) == ()
    nunu = replace(snap.units[unit("Olaf")], id="DA_Nunu19", name="努努和威朗普")
    short = replace(snap, en_names={}, units={**snap.units, nunu.id: nunu})
    assert groups_of(short, {COLLAB: "Kennen, Nunu & Willump\nKennen, Nobody"}) == (frozenset({unit("Kennen"), nunu.id}),)


def fought(stage: str, on: str, count: int | None, *, sure: bool = True, hidden: int = 0, missing: int = 0) -> Round:
    """打过一回合：场上是谁，羁绊栏写着几个合奏；None 是没有这一行。"""
    found, board = Round(stage, 0, 30, level=len(on.split())), units(on)
    found.board = BoardGuess(board, dict.fromkeys(board, 1.0 if sure else 0.1))
    found.panel = TraitPanel(() if count is None else (TraitCount(COLLAB, count, count >= 3),), hidden, missing)
    return found


def test_the_shop_tells_which_ones_have_it(snap):
    """购买框里见过一两个：只剩一组就是整组，剩几组的时候只有大家都有的才算知道。"""
    groups = groups_of(snap)
    left = tuple(tuple(g) for g in groups if unit("Karthus") in g)
    assert len(left) == 2 and find_band(snap, groups, ()) == Band()
    assert find_band(snap, groups, (), Met(units("Karthus"), left)) == Band(units("Karthus"))
    assert find_band(snap, groups, (), Met(units("Karthus Yone"), (units(BAND),))) == Band(tuple(sorted(units(BAND), key=lambda u: (snap.unit_cost(u), u))), True)
    assert find_band(snap, groups, (), Met(units("Olaf Sett"))) == Band(units("Olaf Sett"))              # 哪一组都对不上：表过时了，见过的还算


def test_the_trait_panel_tells_too(snap):
    """羁绊栏写着几个合奏、场上是谁都知道，也推得出来；看错一回不要紧，场上是谁没把握的不算。"""
    groups = groups_of(snap)
    rounds = [fought("2-1", "Kennen Karthus Olaf", 2), fought("2-2", "Kennen Karthus Draven Olaf", 3), fought("2-3", "Olaf Sett", None)]
    assert find_band(snap, groups, rounds) == find_band(snap, groups, (), Met(units("Karthus Yone"), (units(BAND),)))
    assert find_band(snap, groups, [*rounds, fought("2-5", "Kennen Karthus Draven Yone", 4), fought("2-6", "Olaf Kennen", 3)]).whole      # 最后这个多半读错了
    assert find_band(snap, groups, rounds[2:]) == find_band(snap, groups, [fought("2-1", "Kennen Karthus Draven", 3, sure=False)]) == Band()
    both = [fought("2-1", "Karthus Olaf", 1)]                                                            # 两组里都有他
    assert find_band(snap, groups, both) == Band(units("Karthus"))
    assert find_band(snap, groups, both, Met(units("Yone"), (units(BAND),))).whole
    assert find_band(snap, groups, [fought("2-1", "Olaf Sett", 2), *both]) == Band()                     # 对不上的更多
    hidden = [*both, fought("2-2", "Varus Illaoi", None, hidden=2), fought("2-3", "Varus Illaoi", None, missing=1)]
    assert find_band(snap, groups, hidden) == Band(units("Karthus"))                                     # 没看到那一行，不等于没有
    assert find_band(snap, groups, [*both, fought("2-2", "Varus Illaoi", None)]).whole


def test_the_band_gets_one_more_trait(snap, planner):
    more = joined(planner, units(BAND))
    assert all(COLLAB in more.snap.units[u].traits for u in units(BAND)) and not more.snap.traits[COLLAB].unique
    assert COLLAB not in planner.snap.units[unit("Yone")].traits and planner.snap.traits[COLLAB].unique
    assert more.snap.units[SONA].traits.count(COLLAB) == 1 and more.stats is planner.stats and joined(planner, ()) is planner


# ---- 要开合奏的话怎么摆 ----------------------------------------------------------


@pytest.fixture
def stage(few):  # noqa: F811
    """stage(场上, 备战席, 合奏是哪几个) → 看过这份局面的 Lineup。英雄用 test_tft_lineup 里编的。"""
    few.traits["DA_Collab"] = Trait("DA_Collab", "合奏", (3, 5), unique=True, desc="获得物理加成和法术加成。")

    def make(board: str, bench: str, band: str, **more):
        table = Table(few)
        table.lineup.use(joined(table.planner, tuple(band.split())))
        table.look(board, bench, **more)
        return table.lineup

    return make


def test_the_best_board_with_the_collab_open(stage):
    """手里凑得齐的，照能开的里面最能打的摆；主 C、主坦留着。凑不齐、场上没那么多位置的是 None。"""
    band = "巴德 奥拉夫 佐伊 艾克 卡莎"
    lineup = stage("芸阿娜 吉格斯 塔里克 凯南", "巴德 奥拉夫 佐伊", band, best="芸阿娜", two="芸阿娜 凯南")
    way = lineup.opening("DA_Collab", 3)
    assert {"芸阿娜", "巴德", "奥拉夫", "佐伊"} == set(way.units) and set(way.swap.into) == {"巴德", "奥拉夫", "佐伊"} and way.loss >= 0
    assert lineup.opening("DA_Collab", 3) is way and lineup.opening("DA_Collab", 5) is None and lineup.opening("没有的", 3) is None
    assert stage("芸阿娜 吉格斯 塔里克 凯南", "巴德 奥拉夫", band, best="芸阿娜").opening("DA_Collab", 3) is None
    open_ = stage("芸阿娜 巴德 奥拉夫 佐伊", "", band, best="芸阿娜").opening("DA_Collab", 3)
    assert open_.swap is None and open_.loss == 0


def test_the_collab_comes_after_the_items_are_passed_on(stage):
    """“交装备”叫人卖掉谁，要开合奏的摆法里也没有他，接过装备的一定在。"""
    end = route("德莱文", "卡莎", "锤石", carry="卡莎", tank="锤石")
    lineup = stage("芸阿娜 吉格斯 塔里克 凯南", "卡莎 奥拉夫 佐伊", "芸阿娜 塔里克 奥拉夫 佐伊", routes=(end,), best="芸阿娜", two="芸阿娜 吉格斯 塔里克 凯南 卡莎")
    way = lineup.opening("DA_Collab", 3)
    assert lineup._known[1].heirs == (("芸阿娜", "卡莎"),)
    assert set(way.units) == {"卡莎", "塔里克", "奥拉夫", "佐伊"} and "芸阿娜" in way.swap.out and "卡莎" in way.swap.into


def test_how_much_weaker_it_gets(stage):
    """换下去的越能打，亏得越多。"""
    loss = lambda two: stage("芸阿娜 吉格斯 塔里克 凯南", "巴德 奥拉夫 佐伊", "巴德 奥拉夫 佐伊", best="芸阿娜", two=two).opening("DA_Collab", 3).loss  # noqa: E731
    assert loss("") < loss("吉格斯") < loss("吉格斯 塔里克 凯南")


# ---- 说什么 --------------------------------------------------------------------


class Ways:
    """要开几个合奏，就给准备好的那种摆法。"""

    def __init__(self, **ways) -> None:
        self.ways = {int(k[1:]): v for k, v in ways.items()}

    def opening(self, trait: str, people: int):
        assert trait == COLLAB
        return self.ways.get(people)


def way(into: str, out: str = "", loss: float = 0.5, on: str = "Nasus") -> Opening:
    return Opening((*units(on), *units(into)), Swap(units(into), units(out), -loss), loss)


@pytest.fixture
def says(planner):
    """says("3-2", 场上, ways, ……) → {哪一种: 怎么说}。"""
    def make(at: str, on: str, ways: Ways = Ways(), *, band: str = BAND, whole: bool = True, shown: int | None = None, stand=None, nine=None, chances=(), routes=(THRESH, DRAVEN),
             rounds=(), **more):
        s = scene(planner, at, on=on, routes=list(routes), **{"health": 80, "level": 6, **more})
        last = s.now.rounds[-1]
        last.panel = None if shown is None else TraitPanel((TraitCount(COLLAB, shown, shown >= 3),))
        found = Guests(planner)
        found.band, found.joined = Band(units(band), whole), joined(planner, units(band))
        s = replace(s, stand=stand, chances=chances, now=replace(s.now, rounds=(*rounds, last)))
        return {t.kind: t for t in found.rows(s, nine, ways)}

    return make


def test_how_to_open_the_collab(says):
    """差不多强就叫开，写上谁、换下谁；弱不少的先留着，连着输、血还多的时候也可以开。"""
    on, have = "Nasus Olaf Taric Sett", dict.fromkeys(("Kennen", "Draven", "Yone"), 1)
    row = says("3-2", on, Ways(_3=way("Kennen Draven Yone", "Olaf Taric Sett")), copies=have)["合奏"]
    assert row.text == "上 凯南、德莱文、永恩，换下 奥拉夫、塔里克、瑟提，就开 3 个：场上差不多强，打着打着还会送他们的牌" and row.units == units(BAND)
    weak = lambda **more: says("3-2", on, Ways(_3=way("Kennen Draven Yone", "Olaf Taric Sett", 3.0)), copies=have, **more)["合奏"].text  # noqa: E731
    assert weak() == "凯南、德莱文、永恩 先别卖：够开 3 个了，可是现在上去场上会弱不少，等不亏了再开"
    assert weak(streak=-3).endswith("就开 3 个：场上会弱一些，反正在连着输，打几回合换几张牌也划算") and weak(streak=-3, health=40) == weak()
    best = Stand(unit("Nasus"), unit("Nasus"), units("Nasus Kennen Draven Yone"))
    assert says("3-2", on, Ways(_3=way("Kennen Draven Yone", "Olaf Taric Sett", 0)), copies=have, stand=best)["合奏"].text.startswith("照“现组”摆就开 3 个")
    up = Stand(unit("Nasus"), unit("Nasus"), units(on), up=True)
    assert says("3-2", on, Ways(_3=way("Yone")), copies=have, stand=up)["合奏"].text.startswith("升完上 永恩，就开 3 个")


def test_who_to_wait_for(says):
    """凑不齐的：手里的先别卖，这一级最容易见到的在前，没解锁的写在后面。四阶段起不再等。"""
    text = says("2-3", "Nasus Olaf", copies={"Kennen": 1}, level=4)["合奏"].text
    assert text == "凯南 先别卖，再来 2 个就能开：留意 卡尔萨斯（2 费）、雷克顿（2 费）、德莱文（3 费）"
    assert says("2-3", "Nasus Olaf", copies={"Kennen": 1}, level=4, sealed=units("Karthus Renekton"))["合奏"].text.endswith("德莱文（3 费）、永恩（4 费）、卡尔萨斯（2 费，要先解锁）")
    assert says("2-3", "Nasus Olaf", level=4)["合奏"].text.startswith("再来 3 个就能开：留意 凯南（1 费）")
    assert says("2-7", "Nasus Olaf", level=4)["合奏"] and "合奏" not in says("3-1", "Nasus Olaf", level=4)       # 三阶段了手里还一个都没有
    assert says("2-3", "Nasus Olaf", level=4, shop="Yone Sett")["合奏"].text.startswith("再来 3 个就能开：留意 永恩（4 费，商店里有）、凯南（1 费）")
    assert "合奏" not in says("4-1", "Nasus Olaf", copies={"Kennen": 1}) and "合奏" not in says("2-3", "Nasus Olaf", health=8)
    assert "购买框里见到一两个" in says("2-3", "Nasus Olaf", band="")["合奏"].text and "合奏" not in says("4-1", "Nasus Olaf", band="")
    sold = Stand(unit("Draven"), unit("Nasus"), units("Nasus Draven"), heirs=((unit("Kennen"), unit("Draven")),))      # 正叫人卖掉的：不算有，也不叫人再买
    assert says("2-3", "Nasus Kennen Draven", level=4, stand=sold)["合奏"].text == "德莱文 先别卖，再来 2 个就能开：留意 卡尔萨斯（2 费）、雷克顿（2 费）、永恩（4 费）"


def test_when_only_some_of_them_are_known(says, planner):
    """整组还没推出来：说另外几个还不知道，不留半句话。照羁绊栏推出来过的，有一眼对不上不当成没推出来。"""
    half = lambda band: says("2-3", "Nasus Olaf", band=band, whole=False, copies={"Kennen": 1}, level=4)["合奏"].text  # noqa: E731
    assert half("Kennen") == "凯南 先别卖，再来 2 个就能开：另外几个还不知道是谁，购买框里写着合奏的就是"
    assert half("Kennen Yone") == "凯南 先别卖，再来 2 个就能开：留意 永恩（4 费）；另外几个还不知道是谁，购买框里写着合奏的就是"
    found, now, seen = Guests(planner), lambda *rounds: SimpleNamespace(rounds=rounds), Met(units("Kennen"), (units(BAND),))
    rounds = [fought("2-1", "Karthus Olaf", 1), fought("2-2", "Olaf Sett", 2)]
    assert found.meet(now(*rounds[:1]), Met()) is found.joined is found.meet(now(*rounds), Met()) and found.band.units == units("Karthus")
    assert found.meet(now(), seen) is found.joined and found.band.whole
    assert found.meet(now(), Met()) is planner and not found.band.units                                  # 购买框那边清空了：换了一局


def test_it_agrees_with_the_board_we_suggest(says):
    """“现组”那一套本来就开得了的，照它摆；不管单独算要开的话弱几分。"""
    on, best = "Nasus Olaf Taric Sett", Stand(unit("Nasus"), unit("Nasus"), units("Kennen Draven Yone Jhin"), Swap(units("Draven Yone"), units("Olaf Sett"), 3.0))
    for ways in (Ways(), Ways(_3=way("Kennen Draven Yone", "Olaf Taric Sett", 3.0))):
        assert says("3-2", on, ways, copies=dict.fromkeys(("Kennen", "Draven", "Yone", "Jhin"), 1), stand=best)["合奏"].text.startswith("照“现组”摆就开 3 个")


def test_an_open_collab_is_kept(says):
    """开着的别拆，再上谁就到下一档；手里有更能打的一套了，照现组换。羁绊栏写着开了，也算开着。"""
    on = "Kennen Draven Yone Nasus"
    assert says("3-2", on)["合奏"].text == "开着 3 个，打着打着会送他们的牌，先别拆"
    five = Ways(_5=way("Karthus Renekton", "Nasus"))
    assert says("3-2", on, five)["合奏"].text.endswith("先别拆。上 卡尔萨斯、雷克顿，换下 内瑟斯，就开 5 个")
    assert says("3-2", on, Ways(_5=way("Karthus Renekton", "Nasus", 2.0)))["合奏"].text.endswith("先别拆")
    better = Stand(unit("Draven"), unit("Nasus"), units("Nasus Thresh Jhin Mel"), Swap(units("Thresh Jhin Mel"), units("Kennen Draven Yone"), 4.0))
    assert "拆了不亏" in says("4-2", on, stand=better)["合奏"].text and "先别拆" in says("4-2", on, stand=replace(better, swap=None))["合奏"].text
    assert says("5-2", "Nasus Olaf", shown=5)["合奏"].text.startswith("开着 5 个") and says("3-2", on, health=8)["合奏"].text.startswith("开着 3 个")


def test_the_nine_traits_are_a_row_of_faces(says, planner):
    """史密奇怎么解锁单独说，一整行头像；够解锁了的“解锁”那句已经说了。"""
    team = units("Thresh Jhin Galio KSante Lucian Senna Ekko Kennen Olaf")
    nine = Nine("到 9 级上这 9 个", units("Olaf"), team=team)
    assert says("3-2", "Nasus", nine=nine)["史密奇"] == G.Tip("史密奇", "到 9 级上这 9 个", team)
    assert "史密奇" not in says("3-2", "Nasus", nine=Nine("先别换人", ready=True)) and "史密奇" not in says("3-2", "Nasus")


def test_what_they_add_to_the_first_choice(planner, says):
    """首选外挂他们：替下谁，带着的和不带的平均差几名。带的人少、又好不了多少的，不说。"""
    stats = planner.stats[THRESH]
    nine = units("Thresh Jhin Galio KSante Lucian Mel Senna Ekko")
    rows = (Capped((*nine, SMEECH), 400, 3.4), Capped((*nine, unit("Rell")), 300, 5.0), Capped((*units("Olaf Sett Taric"), SMEECH), 30, 1.0))
    planner.stats[THRESH] = replace(stats, capped={9: rows})
    try:
        comp = planner.snap.comp(THRESH)
        found = added(planner, comp, SMEECH)
        assert (found.team, found.out, round(found.without - found.place, 2)) == ((*nine, SMEECH), units("Rell"), 5.0 - round((400 * 3.4 + 30) / 430, 2))
        row = says("4-2", "Nasus", level=7)["后期"]
        assert row.text == "首选外挂 史密奇：9 级替下 芮尔，平均 3.2 名，不带的 5.0 名" and row.units == found.team
        assert "后期" not in says("3-5", "Nasus", level=6) and "后期" in says("3-5", "Nasus", level=7)
        assert "后期" not in says("4-2", "Nasus", copies={"Smeech": 1}) and "后期" not in says("4-2", "Nasus", health=8)
        planner.stats[THRESH] = replace(stats, capped={9: rows}, rates={**stats.rates, SMEECH: 0.02})
        assert added(planner, comp, SMEECH).gain > G.BETTER                                                # 带的人少，可是好得多
        close = (rows[0], Capped((*nine, unit("Rell")), 300, 3.5))
        planner.stats[THRESH] = replace(stats, capped={9: close}, rates={**stats.rates, SMEECH: 0.02})
        assert added(planner, comp, SMEECH) is None
    finally:
        planner.stats[THRESH] = stats
    assert says("4-2", "Nasus")["后期"].text == "首选外挂 史密奇：9 级这样摆，最后 48% 的人带着他"                  # 没有不带他的可比


def test_where_to_turn_for_them(planner, says):
    """首选用不上的：还走得成的路里，哪条带着他，它要的人手里有几个。"""
    comp = {c.id: c for c in planner.comps}
    chances = ((comp[DRAVEN], .6), (comp[THRESH], .3), (comp[ASHE], .1))
    row = says("4-2", "Nasus Galio KSante", routes=(DRAVEN, THRESH), chances=chances)["后期"]
    assert row.text == f"首选用不上 史密奇。转 {comp[THRESH].name} 的话，最后 48% 带着他，要的人手里有 3 个" and SMEECH in row.units
    assert "后期" not in says("4-2", "Nasus Galio", routes=(DRAVEN, THRESH), chances=chances)                   # 手里没几个
    assert "后期" not in says("4-2", "Nasus Galio KSante", routes=(DRAVEN, THRESH), chances=chances[:1])


def test_what_sona_needs(planner, says):
    """娑娜要 10 级，合奏还得开着打一阵：写已经打过几个玩家，选秀、打野怪的回合不算。"""
    stats, ten = planner.stats[THRESH], units("Thresh Jhin Galio KSante Lucian Mel Senna Ekko Vi")
    planner.stats[THRESH] = replace(stats, capped={10: (Capped((*ten, SONA), 200, 2.0), Capped((*ten, unit("Rell")), 900, 2.5))}, rates={**stats.rates, SMEECH: 0.0})
    try:
        rounds = [fought(f"3-{k}", BAND, 5) for k in range(1, 8)]
        row = says("4-2", "Nasus", sealed=[SONA], rounds=rounds)["后期"]
        assert row.text == ("首选外挂 娑娜：10 级替下 芮尔，平均 2.0 名，不带的 2.5 名。她要 10 级，【合奏】弈子在玩家对战期间【灵光一闪】20次："
                            "已经开着合奏打过 5 个玩家")
        assert says("4-2", "Nasus", sealed=[SONA])["后期"].text.endswith("：得先开合奏") and "她要" not in says("4-2", "Nasus", level=10)["后期"].text
        planner.stats[THRESH] = replace(stats, capped={10: (Capped((*ten, SONA), 200, 2.0),)}, rates={**stats.rates, SMEECH: 0.0, SONA: 0.3})
        assert says("4-2", "Nasus", level=10)["后期"].text == "首选外挂 娑娜：10 级这样摆，最后 30% 的人带着她"
    finally:
        planner.stats[THRESH] = stats


# ---- 和别的话合在一起 ------------------------------------------------------------


def test_cards_kept_for_them_are_not_called_useless(planner):
    now = lambda at: SimpleNamespace(hand=SimpleNamespace(now=at))  # noqa: E731
    stand = Stand("", "", (), keep=units("Jhin"), spare=units("Kennen Olaf Sett"))
    found = Guests(planner)
    found.band = Band(units(BAND), True)
    held = found.hold(now((3, 2)), stand, Nine("", team=units("Olaf Thresh")))
    assert held.keep == units("Jhin Kennen Olaf") and held.spare == units("Sett")
    assert found.hold(now((4, 2)), stand, None) is stand and found.hold(now((3, 2)), None, None) is None


def test_collab_counts_as_one_trait(planner):
    """靠合奏才凑够的写明：它算不算一个，没有准话。"""
    more, on = joined(planner, units(BAND)), "Kennen Draven Yone Braum Ekko Nasus Qiyana Samira"             # 算上合奏正好 9 个
    look = lambda level, on, data: G.Smeech(data).look((s := scene(planner, "4-2", on=on, routes=[THRESH], sealed=[SMEECH], level=level)).now, s.routes, None, eager=True)  # noqa: E731
    assert look(9, on, more).text.startswith("场上开着 9 个羁绊（算上合奏），够解锁 史密奇 了") and not look(9, on, planner).ready
    assert "开 9 个羁绊（算上合奏）解锁他" in look(7, on.removesuffix(" Samira"), more).text


def test_collab_does_not_count_when_he_did_not_come(planner):
    """算上合奏开够过一回合，下一回合商店里却没有他：合奏不算，换成不靠它的办法。"""
    found = Guests(planner)
    found.joined = joined(planner, units(BAND))
    found._smeech = G.Smeech(found.joined)
    asked = []
    for name in ("_plain", "_smeech"):
        real = getattr(found, name)
        setattr(found, name, SimpleNamespace(goal=real.goal, opener=real.opener, look=lambda *a, name=name, **k: asked.append((name, k))))
    on = units("Kennen Draven Yone Braum Ekko Nasus Qiyana Samira")                      # 算上合奏正好 9 个
    assert found._leaning(dict.fromkeys(on, 1), ())
    before = Round("5-1", 0, 30, level=9)
    before.board = BoardGuess(on, dict.fromkeys(on, 1.0))
    last = Round("5-2", 30, 60, level=9)
    last.board = before.board
    look = lambda *rounds: found.nine(SimpleNamespace(rounds=rounds), (), None)  # noqa: E731
    look(last), look(before, last), look(replace(before, level=8), last)
    assert asked == [("_smeech", {"eager": True}), ("_plain", {"eager": True}), ("_smeech", {"eager": True})]


def test_only_when_asked_for(planner, snap):
    """打开了选项才说；关着的时候和以前一样，史密奇还在“解锁”里说。"""
    table = TraitTable.from_snapshot(snap, quick=True)
    log = Log(snap, table)(0, bar=True, stage="2-1", level=4, health=[100, 1], gold=20).shop(1, "Kennen Karthus Draven Nasus Olaf", 20)
    log.board(3, "Nasus Olaf Taric Sett").shop(10, "- Karthus Draven Nasus Olaf", 19)
    coach = Coach(planner)
    for r in log.rows:
        coach.feed(r)
    assert coach.look(15).guests == ()
    coach.met = Met(units("Kennen Yone"), (units(BAND),))
    view = coach.look(16)
    assert [t.kind for t in view.guests] == ["合奏"] and view.guests[0].text.startswith("凯南 先别卖，再来 2 个就能开") and unit("Kennen") not in view.stand.spare
    assert COLLAB in coach.lineup.snap.units[unit("Kennen")].traits
    coach.met = None
    assert coach.look(17).guests == () and coach.lineup.planner is planner
    coach.met = Met()
    assert "还不知道" in coach.look(18).guests[0].text
