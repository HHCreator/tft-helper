"""铺垫和决定：最后那套的人什么时候到手、怎么来的，备好了再换还是当场换，换之前刚发生了什么。读数是编的，不联网。"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from test_vod_game import Log
from tft_fake import details, planner, snap  # noqa: F401 — fixture
from vod_fake import table, unit, zh  # noqa: F401 — fixture
from tft_helper.vod import digest as D
from tft_helper.vod import prep as P
from tft_helper.vod import summary as S
from tft_helper.vod.choice import FACTORS, TOGETHER, Choice, pointing
from tft_helper.vod.game import build

LATER = "Galio KSante Nasus Thresh Jhin Mel"


@pytest.fixture()
def game(zh, table):
    """2-5 商店自动刷到烬，先放着；3-1 选了海克斯；4-1 花钱搜到梅尔，一起换上，锤石没见他买就在场上了。"""
    log = Log(zh, table)(0, bar=True, stage="2-1", level=4).board(5, "Nasus Katarina RenataGlasc Samira")
    log.shop(1, "Nasus Katarina RenataGlasc Samira Sett", 20).shop(2, "- Katarina RenataGlasc Samira Sett", 18)
    stages = "2-1 2-2 2-3 2-5 2-6 2-7 3-1 3-2 3-3 3-5 3-6 3-7 4-1 4-2 4-3".split()
    for i, stage in enumerate(stages[1:], 1):
        t = 40.0 * i
        log(t, stage=stage, level=4 if i < 9 else 6)
        if stage == "2-5":
            log.shop(t + 1, "Jhin Ashe Olaf Taric Kennen", 30).shop(t + 3, "- Ashe Olaf Taric Kennen", 26)
        elif stage == "3-2":
            log.shop(t + 1, "Yorick Olaf Ashe Kayn Varus", 40)                                     # 见到约里克，没买
        elif stage == "4-1":
            log.shop(t + 1, "Ashe Olaf Taric Kennen Sett", 50).shop(t + 6, "Mel Galio Olaf Ashe Kayn", 48).shop(t + 8, "- - Olaf Ashe Kayn", 41)
        log.board(t + 12, LATER if i >= 12 else "Nasus Katarina RenataGlasc Samira KSante" if i >= 9 else "Nasus Katarina RenataGlasc Samira")
    end = 40.0 * len(stages)
    log(end - 3, bar=False)(end - 1, result={"place": 1})
    return build(log.rows, zh, table, end)[0]


def test_where_each_champion_came_from(game, zh):
    """自动刷到的、花钱搜到的、没见他买就有了的分开；卖掉以前只算到手那一次。"""
    names = {unit(n): n for n in "Nasus Katarina RenataGlasc Samira KSante Jhin Mel Galio Thresh".split()}
    got = [(names[a.unit], game.rounds[a.at].stage, a.how) for a in P.arrivals(game, D.stocks(game, zh)) if a.unit in names]
    assert ("Nasus", "2-1", P.SHOP) in got and ("Jhin", "2-5", P.SHOP) in got
    assert ("Mel", "4-1", P.ROLL) in got and ("Galio", "4-1", P.ROLL) in got and ("Thresh", "4-1", P.GIFT) in got
    assert [stage for name, stage, _ in got if name == "Jhin"] == ["2-5"]


def test_kept_on_the_bench_or_changed_on_the_spot(game, zh, planner):
    d = D.digest(game, zh, planner, "对局 1")
    assert d.settled == "4-1" and d.landed.rolled == 1 and not d.landed.windfall                # 白拿的锤石上了场才看得到，不算
    came = {u: (how, wait) for u, how, wait in d.landed.came}
    assert came[unit("Jhin")] == (P.SHOP, 9) and came[unit("Mel")] == (P.ROLL, 0) and came[unit("Thresh")] == (P.GIFT, 0)
    assert next(t for t in d.moves if t.stage == "2-5").windfall == (unit("Jhin"),)
    piece = next(p for p in d.prep.pieces if p.unit == unit("Jhin"))
    assert (piece.came, piece.how, piece.on) == ("2-5", P.SHOP, "4-1") and "烬 2-5 自动刷到（4-1 上场）" in D.text(d, zh)
    by = {s.stage: s for s in d.prep.steps}
    assert (by["2-5"].hand, by["2-5"].board) == (1, 1) and (by["2-6"].hand, by["2-6"].board) == (2, 1)
    assert by["2-5"].spent == by["2-5"].mine == 4 and by["4-1"].mine == by["4-1"].spent == 7


def test_expensive_champions_seen_early(game, zh, planner):
    """4-1 以前见到的四费五费：买了的，见到没买的，没见到的。"""
    d = D.digest(game, zh, planner)
    early = {x.unit: (x.stage, x.how, x.kept) for x in d.prep.dears}
    assert early[unit("Jhin")] == ("2-5", P.SHOP, True) and early[unit("Yorick")] == ("3-2", "", False)
    assert d.prep.rest[0] > 5 and d.prep.rest[1] == 1                          # 梅尔 4-1 才见到，最后在场上；锤石要解锁，不算
    said = P.prepared([d] * 4, zh)
    assert any("自动刷到买下的 4 张，最后在场上 100%" in line and "见到没买的 4 张，最后在场上 0%" in line for line in said)


def test_the_summary_says_how_they_prepare(game, zh, planner):
    d = D.digest(game, zh, planner)
    said = "\n".join(P.prepared([d] * 3, zh))
    assert "看得到是哪回合的 3 局" in said and "四费的主 C（3 局）" in said
    assert "前 6 回合 2（1）" in said and "前 2 回合 3（2）" in said and "下回合 6（6）" in said
    assert "备着的（中位放了 9 回合） 25%" in said and "当场搜到 50%" in said and "当场白拿 25%" in said
    assert "买牌的钱花在最后那套的人身上的：前 6 回合以前 100%，那回合 100%" in said
    assert said in S.summary([d] * 3, zh, planner) and P.prepared([replace(d, settled="")], zh) == []


def test_one_thing_at_a_time(game, zh, planner):
    """还没定的回合里，一起发生好几件的说不清是哪件引起的：只数只发生了一件的，和什么都没发生的比。"""
    d = D.digest(game, zh, planner)
    calm = replace(d.landed, stage="3-3", big=False, leveled=None, augments=(), items=(), windfall=(), rolled=0)
    moves = (calm, replace(calm, stage="3-5", items=("x",)), replace(calm, stage="3-6", windfall=("x",), big=True),
             replace(calm, stage="3-1", items=("x",), big=True), replace(calm, stage="3-7", items=("x",), leveled=6, big=True), replace(calm, stage="4-2", big=True))
    (line,) = P._prompted([replace(d, moves=moves)])
    assert "什么都没发生 0%（1 回合）" in line and "只有野怪掉装备 100%（1 回合）" in line and "只有选秀拿装备 0%（1 回合）" in line
    assert "只有自动刷到四五费 100%（1 回合）" in line and "升级" not in line
    when, rounds = P._moments([replace(d, moves=moves)] * 2)
    assert when.endswith("定下来的回合：4-1 2 局")                                     # 定下来以后的 4-2 不算
    assert rounds.endswith("几-1（野怪刚掉装备） 100%（2 回合）；几-3 0%（2 回合）；几-5（刚选完秀） 0%（2 回合）；几-6 100%（2 回合）；几-7（打野怪） 100%（2 回合）")


def test_does_the_new_line_fit_the_items_better(game, zh, planner):
    d = D.digest(game, zh, planner)
    moves = tuple(replace(d.landed, gear=pair, items=items) for pair, items in (((1.0, 2.0), ("x",)), ((1.0, 1.1), ()), ((2.0, 1.0), ()), ((0.0, 3.0), ())))
    (line,) = P._swapped([replace(d, moves=moves)])
    assert "4 次" in line and "更用得上 2 次，更用不上 1 次，差不多 1 次；其中刚得到装备的 1 次：更用得上 1 次" in line


def test_since_when_it_was_plain(game, zh, planner):
    """从哪回合起一直排得进前三：中间断过的，从断了以后算起；条条一样的看不出方向。"""
    d = D.digest(game, zh, planner)
    k = next(k for k, s in enumerate(d.prep.steps) if s.stage == d.settled)
    steps = [replace(s, clues=("过渡",) if j >= k - 4 or j == 1 else ()) for j, s in enumerate(d.prep.steps)]
    steps[k] = replace(steps[k], clues=("过渡", TOGETHER))
    (line,) = P._pointed([replace(d, prep=replace(d.prep, steps=tuple(steps)))] * 2)
    assert "过渡 100% 的局、中位早 4 回合" in line and "合起来 100% 的局、中位早 0 回合" in line
    assert P._pointed([replace(d, old="2026-12-10")]) == []

    def rows(*mine: float) -> Choice:
        return Choice((mine + (0.0, 0.0), *[(0.0,) * len(FACTORS)] * 9))

    assert pointing(rows(1, 0, 0, 0, 0, 0), (2, 2)) == ("装备", TOGETHER) and pointing(rows(0, 0, 0, 0, 0, 0), (2, 2)) == () == pointing(None, (2, 2))
    assert pointing(rows(0, 1, 0, 0, 0, 0), (2, 2)) == ("关键牌",)                    # 二阶段关键牌还不加分


def test_sold_and_bought_again():
    """卖了又买的算两次，最后场上的那个从最后一次算起；搜之前买的不算搜到的，锁着没换的商店还是原来那批。"""
    buy = lambda t: SimpleNamespace(t=t, unit="甲")  # noqa: E731
    offer = lambda t, kind: SimpleNamespace(t=t, kind=kind)  # noqa: E731
    rounds = [SimpleNamespace(offers=o, bought=b, board=None, set_at=99.0, t1=99.0) for o, b in (
        ([offer(0, "refresh")], [buy(5)]), ([offer(40, "refresh")], []), ([offer(80, "refresh"), offer(85, "roll")], [buy(85), buy(86)]),
        ([offer(120, "refresh"), offer(125, "roll")], []), ([offer(160, "still")], [buy(161)]))]
    held = [SimpleNamespace(copies=c) for c in ({}, {"甲": 1}, {}, {"甲": 2}, {})]
    assert [(a.at, a.how) for a in P.arrivals(SimpleNamespace(rounds=rounds), held)] == [(0, P.SHOP), (2, P.SHOP), (4, P.ROLL)]
    got = P.arrivals(SimpleNamespace(rounds=rounds), held)
    fielded = [SimpleNamespace(stage=stage, offers=[], bought=[], board=SimpleNamespace(units=(u,), doubtful=lambda: ()), set_at=20.0, t1=30.0)
               for stage, u in (("3-3", "甲"), ("3-5", "乙"), ("3-6", "丙"))]
    assert [(a.unit, a.how) for a in P.arrivals(SimpleNamespace(rounds=fielded), held)] == [("乙", P.DRAFT), ("丙", P.GIFT)]       # 选完秀马上上场的
    assert P.came(got, "甲", 3, 70.0, 130.0) == (P.SHOP, 0) and P.came(got, "甲", 3, 90.0, 130.0) == (P.SHOP, 1) and P.came(got, "乙", 3, 0.0, 130.0) is None
