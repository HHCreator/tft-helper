"""手里的牌所有摆法一起算分（dev/boards.py）；照它说的最该找哪张、留哪几张（dev/lineup.py）。英雄和羁绊用 test_tft_lineup 里编的。"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import replace
from itertools import combinations
from types import SimpleNamespace

import numpy as np
import pytest

from test_tft_lineup import Table, route, snap  # noqa: F401
from tft_helper.dev import lineup, wording
from tft_helper.dev.boards import CROWD, Sheet


def drawn(rng: np.random.Generator, people: int = 9, traits: int = 5, bond: float = 0.7) -> Sheet:
    """随便编的一张表。"""
    pairs = rng.normal(size=(people, people))
    pairs = np.triu(pairs, 1) + np.triu(pairs, 1).T
    front = rng.random(people) < .5
    return Sheet(tuple(f"人{k}" for k in range(people)), rng.normal(size=people), (rng.random((people, traits)) < .4) * rng.integers(1, 4, (people, traits)).astype(float),
                 rng.integers(0, 2, traits).astype(float), rng.normal(size=(traits, CROWD + 1)).cumsum(1), pairs, bond, np.stack([front, ~front], 1).astype(float), (2, 1), .5)


def plainly(sheet: Sheet, board: tuple[str, ...]) -> float:
    """照说明一样样加起来，不用矩阵。"""
    at = [sheet.units.index(u) for u in board]
    total = sum(sheet.own[k] for k in at)
    for t in range(len(sheet.start)):
        total += sheet.value[t, min(CROWD, int(sheet.start[t] + sum(sheet.joins[k, t] for k in at)))]
    total += sheet.bond * sum(sheet.pairs[a, b] for a in at for b in at if a != b) / max(1, len(at) - 1)
    for side, need in enumerate(sheet.need):
        total -= sheet.short * max(0, need - sum(sheet.sides[k, side] for k in at))
    return total


@pytest.mark.parametrize("bond", (0.0, 0.7))
def test_all_boards_at_once_score_the_same_as_one_by_one(bond):
    sheet = drawn(np.random.default_rng(3), bond=bond)
    for size in (1, 4, 9):
        boards = [tuple(b) for b in combinations(sheet.units, size)]
        assert sheet.score(sheet.rows(*boards)) == pytest.approx([plainly(sheet, b) for b in boards])
        assert [sheet.names(row) for row in sheet.every(size)] == boards


def test_adding_each_one_scores_the_same_as_the_whole_board():
    sheet = drawn(np.random.default_rng(5))
    boards = sheet.every(4, must=("人2",), never=("人7",))
    assert len(boards) == math.comb(7, 3) and boards[:, 2].all() and not boards[:, 7].any()
    found = sheet.joined(boards, sheet.units)
    for row, scores in zip(boards, found):
        on = sheet.names(row)
        assert scores == pytest.approx([-math.inf if u in on else plainly(sheet, (*on, u)) for u in sheet.units])


def test_a_board_that_cannot_be_filled_is_empty():
    sheet = drawn(np.random.default_rng(7), people=3)
    assert sheet.every(4).shape == (0, 3) and sheet.every(1, must=("人0", "人1")).shape == (0, 3)
    assert sheet.every(2, must=("人0", "人1")).tolist() == [[1, 1, 0]]


# ---- 最该找哪张、留哪几张 --------------------------------------------------------


@pytest.fixture
def table(snap):  # noqa: F811
    snap.unit_stats.update(dict.fromkeys(snap.units))
    found = Table(snap)
    vars(found.planner).update(usual=Counter(), others=lambda unit: 12)
    plain = found.now
    found.now = lambda *args, opened="", **more: (now := plain(*args, **more), setattr(now, "unlocked", frozenset(opened.split())))[0]
    return found


def test_the_card_to_look_for_makes_this_board_stronger(table):
    """临时主 C 差一张就两星，最该找他；还有空位时，能给他多开羁绊的也写。"""
    board = "芸阿娜 吉格斯 塔里克 凯南"
    found = table.look(board, pair="芸阿娜", best="芸阿娜", at=(2, 5))
    first = found.finds[0]
    assert (first.unit, first.star, first.why) == ("芸阿娜", 2, "再来 1 张就 2 星") and set(first.team) == set(board.split())
    assert dict(found.tiers) == {"T_0": 1, "T_5": 1}
    more = next(f for f in table.look(board, best="芸阿娜", at=(2, 5), level=5).finds if f.unit == "韦鲁斯")
    assert more.star == 1 and "给芸阿娜多开 迅击鼓手 3" in more.why and "韦鲁斯" in more.team


def test_what_would_make_the_board_stronger(table):
    """来了就能变强的都列着，强得多的在前：商店里正好有，就说买。只是贵一点、羁绊不多的，不值得买。"""
    better = {f.unit: f for f in table.look("芸阿娜 佐伊 塔里克 凯南", best="芸阿娜", pair="塔里克").better}
    assert better["巴德"].why == "给芸阿娜多开 迅击鼓手 2" and "巴德" in better["巴德"].team and better["塔里克"].why == "再来 1 张就 2 星"
    gains = [f.gain for f in better.values()]
    assert gains == sorted(gains, reverse=True) and gains[0] > lineup.FOUND > gains[-1] >= lineup.WORTH
    assert table.look("芸阿娜 吉格斯 塔里克 凯南", best="芸阿娜").better == ()                              # 吉格斯换成巴德：1 费换成 3 费，别的没变


def test_one_more_card_and_he_stays(table):
    """正要换下 1 星的吉格斯，手里有他两张：再来一张不比换上巴德差，就算好得不多也列着，商店里正好有时说“就不用换下他”。"""
    about = dict(best="芸阿娜", pair="吉格斯")
    found = table.look("芸阿娜 吉格斯 塔里克 凯南", "巴德", **about)
    (stays,) = found.better
    assert found.swap.out == ("吉格斯",) and stays.unit == "吉格斯" and stays.star == 2 and lineup.EFFORT <= stays.gain < lineup.WORTH
    assert table.look("芸阿娜 吉格斯 塔里克 凯南", "巴德", at=(4, 2), **about).better == ()                    # 四阶段一费的 2 星也不如三费的
    late = lambda **more: table.look("芸阿娜 吉格斯 韦鲁斯 塔里克", "凯南 佐伊", best="芸阿娜", at=(4, 2), **more)  # noqa: E731
    before = late(pair="韦鲁斯")
    assert before.swap.out == ("韦鲁斯",) and "韦鲁斯" in {f.unit for f in before.better}
    assert "韦鲁斯" in late(two="韦鲁斯", then=True).units                                                  # 真买了：升了星重新比，不抱着刚才那套不放


def test_cards_the_shop_cannot_give_are_not_looked_for(table, snap):  # noqa: F811
    """这一级见不到的、还没解锁的不写。"""
    board = "芸阿娜 卢锡安 塔里克 凯南"                                                                   # 巴德一来，两个羁绊都开
    finds = lambda **more: {f.unit for f in table.look(board, best="芸阿娜", **more).finds}  # noqa: E731
    assert "巴德" not in finds(level=3) and "巴德" in finds(level=5)                                       # 三费的，3 级见不到
    snap.units["巴德"] = replace(snap.units["巴德"], unlock="激活【独奏】。")
    assert "巴德" not in finds(level=5) and "巴德" in finds(level=5, opened="巴德")


def test_newcomers_the_first_choice_has_no_use_for_are_not_looked_for_late(table):
    """四阶段起，首选用不上的新人再强也不叫人找；升星的、首选要的照写。"""
    finds = lambda at, *routes, **more: {f.unit for f in table.look("芸阿娜 吉格斯 塔里克 凯南", best="芸阿娜", at=at, level=5, routes=list(routes), **more).finds}  # noqa: E731
    assert "韦鲁斯" in finds((3, 5)) and finds((4, 2)) == set()
    assert "韦鲁斯" in finds((4, 2), route("韦鲁斯", "锤石")) and "芸阿娜" in finds((4, 2), pair="芸阿娜")


def test_a_card_already_sought_stays_on_the_list(table, monkeypatch):
    """这回合说过最该找谁，机会差一点点不改口；下一回合重新来。"""
    monkeypatch.setattr(lineup, "FINDS", 1)
    look = lambda at, then=True: [f.unit for f in table.look("芸阿娜 吉格斯 塔里克 凯南", best="芸阿娜", at=at, level=5, then=then).finds]  # noqa: E731
    first = look((2, 5), then=False)
    table.planner.usual[first[0]] = 4                                                                      # 别人拿走几张，他少见了一点
    assert look((2, 5)) == first and look((2, 6)) != first


def test_what_to_keep_on_the_bench(table):
    """最后用得上的留着；差一张就升星、又有点机会用上的也留；别的写用不上。"""
    comps = (route("卡莎", "德莱文", "锤石", "布隆").comp, route("巴德", "艾克", "锤石").comp)
    now = table.now("芸阿娜 吉格斯 塔里克 凯南", "锤石 德莱文 奥拉夫 艾克", best="芸阿娜", two="芸阿娜 吉格斯 塔里克 凯南", pair="艾克", at=(2, 5), level=4)
    found = table.lineup.look(now, [route("卡莎", "德莱文", "锤石", "布隆")], likely=((comps[0], .8), (comps[1], .2)))
    bench = {*found.keep, *found.spare}
    assert bench <= {"锤石", "德莱文", "奥拉夫", "艾克"} and not bench & set(found.units)
    assert {"锤石", "德莱文"} <= {*found.keep, *found.units} and "奥拉夫" in found.spare
    assert "艾克" in {*found.keep, *found.units}                                                           # 有两张，那条路也有两成机会
    assert set(table.lineup.look(now, []).keep) == set(found.keep)                                         # 说过先别卖的，这回合里不改口
    table.lineup.forget()
    assert table.lineup.look(now, []).keep == ()


def test_the_first_choice_s_own_cards_are_never_called_useless(table):
    """首选要的，走成的机会再小也先别卖：页面上正列着它，不能又说它的牌用不上。"""
    now = table.now("芸阿娜 吉格斯 塔里克 凯南", "德莱文 奥拉夫", best="芸阿娜", two="吉格斯 塔里克 凯南", at=(4, 2))
    pick, other = route("卡莎", "德莱文"), route("佐伊", "锤石")
    look = lambda *routes: (table.lineup.forget(), table.lineup.look(now, routes, likely=((pick.comp, .01), (other.comp, .5))))[1]  # noqa: E731
    assert look(other).keep == () and set(look(other).spare) == {"德莱文", "奥拉夫"}
    assert look(pick).keep == ("德莱文",) and look(pick).spare == ("奥拉夫",)


def test_the_one_for_the_next_place_is_kept_early(table):
    """升一级就轮到他上场的，过渡的时候留着；四阶段起多半等不到了，最后也有点机会用得上的才留。"""
    where, some = ("芸阿娜 吉格斯 塔里克 凯南", "奥拉夫 奇亚娜"), route("奥拉夫", "锤石").comp
    look = lambda at, *likely: table.lineup.look(table.now(*where, best="芸阿娜", two="芸阿娜 吉格斯 塔里克 凯南", at=at), [], likely=likely)  # noqa: E731
    assert look((2, 5)).keep == ("奥拉夫",) and look((2, 5)).spare == ("奇亚娜",)                             # 多一个位置：上他多开 主宰 2
    assert look((4, 2)).keep == () and look((4, 2), (some, .2)).keep == ("奥拉夫",)


def test_a_card_bought_seconds_ago_is_not_talked_about(table):
    """刚买进来几秒的，还不知道他留不留：备战席那句先不提；该上场的照样马上说。"""
    look = lambda **more: table.look("芸阿娜 吉格斯 塔里克 凯南", "奥拉夫 奇亚娜", best="芸阿娜", two="芸阿娜 吉格斯 塔里克 凯南", **more)  # noqa: E731
    assert look(new="奇亚娜").keep == ("奥拉夫",) and look(new="奇亚娜").spare == () and look(new="奥拉夫 奇亚娜").keep == ()
    assert table.look("芸阿娜 吉格斯 塔里克 凯南", "巴德", best="芸阿娜 吉格斯", new="巴德").swap.into == ("巴德",)


def test_how_it_is_worded(table, snap):  # noqa: F811
    """一行写手里最能打的一套开着什么，一行写先换谁，一行写最该找哪几张，一行写备战席上留谁。"""
    board, planner = "芸阿娜 吉格斯 塔里克 凯南", SimpleNamespace(snap=snap, name=lambda i: snap.traits[i].name if i in snap.traits else i)
    rows = lambda stand: {t.kind: t for t in wording.field(planner, SimpleNamespace(stand=stand))}  # noqa: E731
    stand = table.look(board, "巴德 奥拉夫", best="芸阿娜 吉格斯", two="芸阿娜", pair="塔里克", level=4, at=(2, 5))
    said = rows(stand)
    assert list(said) == ["现组", "场上", "最该找", "备战席"] and said["现组"].units == stand.units and "巴德" in stand.units
    assert said["现组"].text.startswith("手里最能打的一套，开着 ") and "迅击鼓手 2" in said["现组"].text and "独奏" not in said["现组"].text
    assert said["场上"].text.startswith("巴德 换下 吉格斯") and said["最该找"].text.startswith("塔里克（再来 1 张就 2 星）")
    assert said["备战席"].text == "奥拉夫 多半用不上，缺钱可以卖"
    done = rows(table.look("芸阿娜 韦鲁斯 塔里克 奥拉夫", best="芸阿娜", two="芸阿娜 韦鲁斯 塔里克 奥拉夫", at=(2, 5)))
    assert done["现组"].text == "场上这套已经是手里最能打的，还开着 迅击鼓手 2、主宰 2" and done["现组"].units == () and "场上" not in done and "备战席" not in done
