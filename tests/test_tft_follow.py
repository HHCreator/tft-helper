"""选路（开发者功能）：手里的东西指着哪条路就先照哪条走，不拿装备筛路。

阵容用 tests/fixtures/metatft 里的四个，详情见 tft_fake.py 的 details：古典乐锤石（8 级找四费）前期靠打工的人，
主宰艾希、非主流奇亚娜（6 级追二费）、花式射手德莱文（7 级追三费）前期上的就是最后那几个。
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from tft_fake import ASHE, DRAVEN, QIYANA, THRESH, details, planner, snap  # noqa: F401 — fixture
from tft_helper.dev import follow as F
from tft_helper.dev.routes import MAX_AVG, Hand, Planner

EDGE, WHISPER = "DA_InfinityEdge", "DA_LastWhisper"
JAZZ_EARLY = "KSante Katarina Nasus RenataGlasc Samira"        # 走古典乐锤石的人 5 级时场上最常是这几个，大多打工


def team(names: str) -> frozenset[str]:
    return frozenset(f"DA_{name}19" for name in names.split())


def ids(advice) -> list[str]:
    return [r.comp.id for r in advice.routes]


def scores(planner, hand: Hand) -> dict[str, dict[str, float]]:
    return {line.comps[0].id: dict(zip(F.FACTORS, line.scores)) for line in F.lines(planner, hand)}


def test_the_stand_ins_point_at_their_route(planner, snap):
    """四费的路前期靠打工的人：最后用不用得上看不出来，和走这条路的人这时候的场上比就看得出来。"""
    assert planner.stats[THRESH].early[5]["DA_Nasus19"] == 1 and planner.stats[THRESH].early[4]["DA_Kennen19"] < 0.5
    got = scores(planner, Hand(on=team(JAZZ_EARLY)))
    assert got[THRESH]["手里的人"] == len(team(JAZZ_EARLY) & set(snap.comp(THRESH).units)) == 2
    assert got[THRESH]["过渡"] > 1 > 0 > got[ASHE]["过渡"] and got[QIYANA]["过渡"] < got[THRESH]["过渡"]
    bench = scores(planner, Hand(copies=dict.fromkeys(team(JAZZ_EARLY), 1) | {"DA_Ashe19": 0}, now=(2, 5)))
    assert bench == got                                                         # 备战席上的也算，没写场上有谁就按这回合一般几级
    big = frozenset(snap.comp(THRESH).units)                                    # 8 个人以上没有过渡阵容可比，和最后的比
    assert scores(planner, Hand(on=big))[THRESH]["过渡"] == max(x["过渡"] for x in scores(planner, Hand(on=big)).values())


def test_items_add_to_a_route_but_never_shut_one(planner):
    """装备接不上奇亚娜，原来的选路早把她筛掉了；场上都是她的人，她就排第一。"""
    bare = Hand(built={EDGE: 1, WHISPER: 1}, now=(2, 5))
    hand = replace(bare, on=team("Qiyana Evelynn Kennen Gragas Ekko"))
    assert QIYANA not in [r.comp.id for r in planner.advise(hand).routes]
    advice, without = F.follow(planner, hand), F.follow(planner, bare)
    assert ids(advice)[0] == QIYANA and QIYANA not in ids(without) and len(advice.routes) == len(without.routes) == F.SHOWN
    assert {i for i, _ in without.pick.items} == {EDGE, WHISPER}


def test_a_reroll_is_only_joined_early(planner):
    """追二费的路 3-1 以前没开始走就不再列；手里已经有一半以上是它的人、或者主 C 有好几张了，就照样列。"""
    bow = Hand(built={EDGE: 1}, copies={"DA_Ashe19": 2})
    assert ASHE in ids(F.follow(planner, replace(bow, now=(3, 1)))) and ASHE not in ids(F.follow(planner, replace(bow, now=(3, 2))))
    ashe = planner.snap.comp(ASHE)
    going = replace(bow, now=(4, 1), on=frozenset([*ashe.units[:3], *team("Kennen Nasus")]))
    assert F.joined(going, ashe) and ids(F.follow(planner, going))[0] == ASHE
    assert not F.joined(Hand(on=frozenset([*ashe.units[:2], *team("Kennen Nasus")])), ashe)
    assert ASHE in ids(F.follow(planner, replace(bow, now=(4, 1), copies={"DA_Ashe19": 5})))


def test_an_early_emblem_puts_its_route_first(planner, snap):
    """二阶段拿到只帮一个羁绊的：名字里有它的那条提到最前，平均名次差一点也列；后来才拿到的只加分。"""
    trait = next(t for t in snap.comp(ASHE).name_ids if t in snap.traits)
    hand = Hand(built={EDGE: 1, WHISPER: 1}, now=(2, 3), on=team(JAZZ_EARLY), toward=frozenset([trait]))
    assert ids(F.follow(planner, hand))[0] == THRESH
    advice = F.follow(planner, replace(hand, led=frozenset([trait])))
    assert ids(advice)[0] == ASHE == advice.pick.comp.id and THRESH in ids(advice)
    got = scores(planner, hand)
    assert got[ASHE]["海克斯和纹章"] == 1 and got[THRESH]["海克斯和纹章"] == 0


def test_weak_and_doubted_comps_are_not_listed(snap, details):
    weak = replace(snap, comps=tuple(replace(c, avg=MAX_AVG + 0.1) if c.id == THRESH else c for c in snap.comps))
    hand = Hand(on=team(JAZZ_EARLY), now=(3, 5))
    assert THRESH not in ids(F.follow(Planner(weak, details), hand))
    advice = F.follow(Planner(snap, details, {THRESH: 0.7}), hand)
    assert THRESH not in ids(advice) and [c.id for c in advice.doubted] == [THRESH]


def test_close_scores_go_to_the_better_place(planner):
    """几条路差不多合手的，先走预计名次好的；有人抢的名次就差了。手里几张只写出来，不扣名次。"""
    hand = Hand(built={EDGE: 1}, now=(2, 1))
    free = F.follow(planner, hand)
    assert free.pick.place == min(r.place for r in free.routes if r.score >= free.routes[0].score - F.CLOSE)
    draven = replace(hand, now=(3, 5), copies={"DA_Draven19": 0})
    alone = next(r for r in F.follow(planner, draven).routes if r.comp.id == DRAVEN)
    assert alone.cards == 0 and alone.place == pytest.approx(planner.snap.comp(DRAVEN).avg) and alone.keys[0].have == 0
    crowded = next(r for r in F.follow(planner, replace(draven, copies={"DA_Draven19": 4}, rivals={"DA_Draven19": 2})).routes if r.comp.id == DRAVEN)
    assert crowded.place > alone.place + 0.2


def test_who_to_field_on_the_way(planner, snap):
    """走一条路，这个等级先上谁：几级就几个，按走它的人场上最常见的排；谁都会上的另外列。"""
    hand = Hand(now=(2, 5))
    five = F.fillers(planner, hand, snap.comp(THRESH))
    assert set(five) == team(JAZZ_EARLY) and len(F.fillers(planner, replace(hand, now=(3, 5)), snap.comp(THRESH))) == 6
    assert len(F.fillers(planner, Hand(on=team("Nasus Kennen Ekko Samira")), snap.comp(THRESH))) == 4         # 写了场上有谁，就按场上几个人算
    many = F.common(planner, hand, 8)
    assert len(many) == 8 and set(five) & set(many) and F.common(planner, hand, 3) == many[:3]


def test_only_early_pointers_lead(snap):
    """指路的海克斯、纹章：第一个海克斯是 2-1 选的，算二阶段；手里的纹章还没到 3-2 时才算。"""
    points = {"a1": ("T1",), "a2": ("T2", "T3"), "e1": ("T4",)}
    everything = frozenset(["T1", "T2", "T3", "T4"])
    assert F.pointed(points, ["a1", "a2"], ["e1", "剑"], (3, 5)) == (everything, frozenset(["T1"]))
    assert F.pointed(points, ["a1"], ["e1"], (2, 5)) == (frozenset(["T1", "T4"]), frozenset(["T1", "T4"]))
    assert F.pointed(points, ["没指路的", "a2"], [], (4, 2)) == (frozenset(["T2", "T3"]), frozenset())
    assert F.pointed(points, [], [], (2, 1)) == (frozenset(), frozenset())


def test_nothing_in_hand_gives_no_route(planner):
    assert F.follow(planner, Hand()).routes == () and F.follow(planner, Hand()).pick is None
