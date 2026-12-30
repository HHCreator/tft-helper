"""海克斯和阵容：一张海克斯偏哪种路（dev/follow.py 的 lean），三选一时怎么比（dev/picks.py）。局面是编的。"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from test_tft_coach import scene
from tft_fake import ASHE, DRAVEN, QIYANA, THRESH, details, planner, snap  # noqa: F401
from tft_helper.data.models import Augment
from tft_helper.dev import follow as F
from tft_helper.dev import picks as P
from tft_helper.dev.coach import because
from tft_helper.dev.routes import Hand

ROLLS, EXP, CLONE, LOSS, PUNCH, RELIC, ODD = (f"DA_{n}" for n in (
    "RollingForDays", "ClearMind", "Cloning", "CalculatedLoss", "BoxingLessons", "RadiantRelic", "19_PentakillPrismaticTour"))


def made(kinds: str, details: str = "", desc: str = "", ident: str = "DA_X") -> Augment:  # noqa: F811
    return Augment(ident, "某海克斯", "Gold", desc, "A", tuple(kinds.split()), tuple(details.split()))


# ---- 偏哪种路 --------------------------------------------------------------------


@pytest.mark.parametrize("augment, value, why", [
    (made("经济", "大量经济 持续经济"), 0.5, ("给钱",)),
    (made("经济", "给经验"), 1.0, ("给经验",)),
    (made("经济", "给刷新 持续经济"), -0.5, ("给 D",)),
    (made("经济", "给棋子", "获得3个4费弈子"), 1.0, ("给高费棋子",)),
    (made("经济", "给棋子", "获得3个2费弈子"), -0.5, ("给低费棋子",)),
    (made("经济", "给棋子 持续经济", "获得1个在你棋盘上随机弈子的复制体"), -0.5, ("给低费棋子",)),
    (made("经济", "给经验 给刷新", "4经验值和3次免费刷新"), 0.25, ("给经验",)),             # 两边都帮
    (made("经济", "给刷新 大量经济", "获得26金币。超过50金币后"), 0.0, ()),                 # 一次给很多钱，也给刷新
    (made("经济", "随机", "投掷3个骰子"), 0.0, ()),
    (made("装备", "大量装备"), 0.0, ()), (made("战力"), 0.0, ()), (made("战力", "延迟战力"), 0.0, ()),       # 哪种路都用得上
    (made("装备", "延迟装备 大量装备"), 0.5, ("装备来得慢",)),
    (made("装备 经济", "延迟装备 给经验"), 1.0, ("给经验",)),                               # 已经看得出给什么的，不再算慢
    (made("装备 经济", "绑羁绊 持续经济"), 0.0, ()),                                        # 点名羁绊的只看点的是谁
    (made("特殊", "换海克斯"), 0.0, ()), (made(""), 0.0, ()),
    (made("经济", "给刷新", "在你到达8级时，获得20次商店刷新", "DA_EpicRolldown"), 1.0, ("到 8 级给 D",)),
])
def test_which_way_an_augment_leans(augment, value, why):
    assert (F.lean(augment).value, F.lean(augment).why) == (value, why)


def test_the_pick_follows_the_augments(planner):  # noqa: F811
    """选了给 D 的，追三星的路加分、打到后期的扣分；给经验的反过来。"""
    def tilt(*augments: str) -> dict[str, float]:
        hand = Hand(on=frozenset(), copies={"DA_Nasus19": 1}, augments=frozenset(augments), now=(2, 2))
        return {line.comps[0].id: dict(zip(F.FACTORS, line.scores))["海克斯偏向"] for line in F.lines(planner, hand)}

    assert tilt(ROLLS)[THRESH] < 0 < tilt(ROLLS)[DRAVEN] == tilt(ROLLS)[ASHE]
    assert tilt(EXP)[THRESH] > 0 > tilt(EXP)[DRAVEN] and not any(tilt().values())
    assert tilt(EXP)[THRESH] > tilt(ROLLS, EXP)[THRESH] > 0 and not any(tilt("DA_AugmentedPower").values())       # 给战力的哪种路都用得上


def test_why_an_augment_changed_the_pick(planner):  # noqa: F811
    hand = Hand(copies={"DA_Nasus19": 1}, now=(2, 2))
    route = lambda i: planner.route(planner.snap.comp(i), hand, (), 0.0, ready=True)  # noqa: E731
    draven, thresh = planner.snap.comp(DRAVEN), planner.snap.comp(THRESH)
    assert because(planner, hand, replace(hand, augments=frozenset([ROLLS])), thresh, route(DRAVEN)) == "选了 D个痛快！（给 D），更合低费追三星的"
    assert because(planner, hand, replace(hand, augments=frozenset([EXP])), draven, route(THRESH)) == "选了 清晰头脑（给经验），更合打到后期的"


# ---- 三选一 ----------------------------------------------------------------------


@pytest.fixture
def choose(planner):  # noqa: F811
    """choose("2-1", [阵容……], 三张, ……) → 怎么比。"""
    def make(stage: str, routes: list[str], *cards: str, changed: tuple[str, ...] = (), kind: str = "augment", **how) -> P.Choice | None:
        how.setdefault("on", "Nasus KSante Galio")
        s = scene(planner, stage, routes=routes, choice={"kind": kind, "cards": list(cards)}, **how)
        offered = tuple(("DA_Before", c) if c in changed else (c,) for c in cards)
        return P.Picks(planner).look(replace(s, now=replace(s.now, picks=(SimpleNamespace(kind=kind, offered=offered),))))

    return make


def texts(choice: P.Choice) -> dict[str, str]:
    return {c.id: c.text for c in choice.cards}


def test_the_card_for_the_route_wins(choose):
    """同样三张：追三星的选给 D 的，打到后期的选给经验的，哪怕档位低一点。"""
    low, high = (choose("3-2", [comp], ROLLS, EXP, "DA_AugmentedPower") for comp in (ASHE, THRESH))
    assert low.best == ROLLS and high.best == EXP
    assert texts(low)[ROLLS] == "给 D，合追三星的首选" and texts(low)[EXP] == "给经验，更合打到后期的路"
    assert texts(high)["DA_AugmentedPower"] == "几条路都能用"
    assert [c.id for c in low.cards] == [ROLLS, EXP, "DA_AugmentedPower"]


def test_recommended_by_the_site(choose):
    said = texts(choose("3-2", [DRAVEN, THRESH], CLONE, RELIC, EXP))
    assert said[CLONE] == "MetaTFT 给首选推荐的，给低费棋子，合追三星的首选"
    assert said[RELIC].startswith("MetaTFT 给锤石那条推荐的")
    assert texts(choose("3-2", [DRAVEN, QIYANA], CLONE))[CLONE].startswith("MetaTFT 给几条路推荐的")


def test_a_trait_nobody_plays(choose, planner):  # noqa: F811
    """点名的羁绊几条路都不玩：二阶段说清楚要改走哪个，后面就别选了。"""
    trait = P.Picks(planner).points[ODD]
    assert not any(set(trait) & set(c.name_ids) for c in planner.comps)
    late = choose("3-2", [DRAVEN], ODD, "DA_AugmentedPower")
    assert late.best == "DA_AugmentedPower" and texts(late)[ODD] == "要玩 五杀乐队：列着的几条路都不玩"
    renegade = "DA_Renegade19_HighRolling"
    early, on_it = choose("2-1", [DRAVEN], renegade), choose("2-1", [QIYANA], renegade)
    assert texts(early)[renegade] == "要玩 非主流：选了就改走 非主流 奇亚娜"
    assert texts(on_it)[renegade].startswith("MetaTFT 给首选推荐的，点名 非主流，首选用得上") and on_it.cards[0].score > early.cards[0].score + 1


def test_the_moment_matters(choose):
    """血不多了要马上能打的；4-2 才拿的经济赚不回来；正在连赢的不选输了才给的。"""
    early, healthy, dying = (choose(at, [THRESH], EXP, PUNCH, health=hp) for at, hp in (("2-1", 100), ("4-2", 90), ("4-2", 15)))
    assert early.best == EXP and healthy.best == dying.best == PUNCH
    assert "血不多了，先要马上能打的" in texts(dying)[PUNCH] and "等不到它赚回来" in texts(dying)[EXP]
    assert "攒不了几回合" in texts(healthy)[EXP] and "攒不了" not in texts(early)[EXP]
    assert "现在正连赢" in texts(choose("2-1", [THRESH], LOSS, streak=3))[LOSS]
    assert texts(choose("2-1", [THRESH], LOSS, streak=-2))[LOSS] == "连败攒钱，合打到后期的首选"


def test_cards_not_wanted_can_be_changed_first(choose):
    """不打算选的先换掉看看；换过的那格不能再换。"""
    assert choose("3-2", [ASHE], ROLLS, EXP, RELIC).swap == (EXP, RELIC)
    assert choose("3-2", [ASHE], ROLLS, EXP, RELIC, changed=(EXP,)).swap == (RELIC,)


def test_only_while_choosing(choose, planner):  # noqa: F811
    assert choose("3-2", [ASHE], "DA_没见过", kind="item") is None and choose("3-2", [ASHE], "DA_没见过") is None
    assert P.Picks(planner).look(scene(planner, "3-2", on="Ashe", routes=[ASHE])) is None


def test_what_a_route_wants(planner):  # noqa: F811
    route = lambda i: scene(planner, "2-1", on="Ashe", routes=[i]).routes[0]  # noqa: E731
    assert P.wanted(planner, route(THRESH)) == ("给经验、给高费棋子的，再是给钱的", ("远征", "光明圣物", "心之钢"))
    assert P.wanted(planner, route(ASHE)) == ("给 D、给低费棋子的，再是给装备、给战力的", ())


def test_one_augment_in_three_sizes_is_listed_once():
    """只推荐了一种大小的，照原来的名字写。"""
    names = ("意外之礼", "意外之礼+", "剑之工匠 II", "纵深", "纵深 II", "纵深 III", "DD街区", "克隆")
    known = SimpleNamespace(snap=SimpleNamespace(augments=dict.fromkeys(names), name=str), level=lambda comp: 8)
    way = SimpleNamespace(comp=SimpleNamespace(augments=[SimpleNamespace(id=n) for n in names]))
    assert P.wanted(known, way)[1] == ("意外之礼", "剑之工匠 II", "纵深", "DD街区")
