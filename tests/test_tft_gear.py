"""神器、光明装备、纹章：哪个阵容合用、给谁带（dev/gear.py），锻造器几选一选哪件（dev/picks.py）。带着它平均第几是编的。"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import replace
from types import SimpleNamespace

import pytest

from test_tft_coach import said, scene
from tft_fake import ASHE, DRAVEN, QIYANA, THRESH, details, planner, snap  # noqa: F401
from tft_helper.dev import gear as G
from tft_helper.dev import tips as T
from tft_helper.dev.coach import because
from tft_helper.dev.follow import FACTORS, follow, lines
from tft_helper.dev.picks import Choice, Picks
from tft_helper.dev.routes import FEW, LIKED, STRANGE, Hand, Planner
from vod_fake import unit, units

HYDRA, DAWN, FOCUS, BLADE = (f"DA_Artifact_{n}" for n in ("TitanicHydra", "SilvermereDawn", "HorizonFocus", "GamblersBlade"))
HITMAKER, MOSHER, ARCANIST = (f"DA_{n}19_Emblem" for n in ("Hitmaker", "Mosher", "Arcanist"))
SHINY_EDGE, SHINY_BUFF = "DA_InfinityEdgeRadiant", "DA_BlueBuffRadiant"


def worn(raw: dict, **rows) -> dict:
    """往一份 comp_details 里加几件装备。rows：装备 → (几局, 平均第几, 多半给谁带)。"""
    return {"results": {**raw["results"], "itemNames": raw["results"]["itemNames"] + [
        {"itemNames": item, "pcnt": .1, "count": count, "avg": avg, "units": [{"units": unit(who), "item_pick": .6}, {"units": unit("Nasus"), "item_pick": .02}]}
        for item, (count, avg, who) in rows.items()]}}


@pytest.fixture(scope="module")
def geared(snap, details) -> Planner:  # noqa: F811
    """巨型九头蛇合德莱文那个阵容的卡莎，密银黎明合锤石那个阵容的烬；视界专注在德莱文那个阵容里没几个人带，带了也不好。"""
    return Planner(snap, {
        **details,
        DRAVEN: worn(details[DRAVEN], **{HYDRA: (3000, 3.6, "Kaisa"), DAWN: (3000, 4.6, "Draven"), FOCUS: (60, 4.3, "Swain")}),
        THRESH: worn(details[THRESH], **{HYDRA: (3000, 4.25, "KSante"), DAWN: (3000, 3.9, "Jhin"), FOCUS: (3000, 4.2, "Vladimir"),
                                         SHINY_EDGE: (3000, 3.8, "Jhin"), SHINY_BUFF: (3000, 4.3, "Vladimir")}),
    })


@pytest.fixture
def bench(geared):
    """bench("3-5", "Draven Braum", [装备……], [阵容……], ……) → 装备栏里有这几件时的局面。最前面那个是临时主 C，第二个是主坦。"""
    def make(stage: str, on: str, items: list[str], routes: list[str], **more) -> T.Scene:
        s, board = scene(geared, stage, on=on, routes=routes, **more), units(on)
        return replace(s, now=replace(s.now, bench=tuple(items)), stand=SimpleNamespace(units=board, carry=board[0], tank=board[1]))

    return make


# ---- 合不合 ----------------------------------------------------------------------


def test_compared_with_others_of_its_kind(geared, planner):  # noqa: F811
    """只和这个阵容里同一种装备比。局数少的看有多少人这么带：没什么人带的往不合那边收，一局都没有的就是不合。"""
    comp = geared.snap.comp(DRAVEN)
    total = 3000 + 3000 + 60
    usual, liked = (3000 * 3.6 + 3000 * 4.6 + 60 * 4.3) / total, math.log2(3000 / (total / 3))
    assert geared.suits(comp, HYDRA) == pytest.approx((3000 * (usual - 3.6) + FEW * LIKED * (liked - 1)) / (3000 + FEW))
    assert geared.suits(comp, FOCUS) == pytest.approx((60 * (usual - 4.3) - FEW * STRANGE) / (60 + FEW))
    assert geared.suits(comp, HYDRA) > .4 > 0 > geared.suits(comp, FOCUS) > geared.suits(comp, BLADE) == -STRANGE > geared.suits(comp, DAWN)
    assert geared.holder(comp, HYDRA) == unit("Kaisa") and geared.holder(comp, BLADE) == ""           # 内瑟斯偶尔带的不算
    thresh = geared.snap.comp(THRESH)
    assert geared.suits(thresh, MOSHER) == planner.suits(planner.snap.comp(THRESH), MOSHER)            # 神器再多，纹章也只和纹章比


def test_the_pick_follows_the_artifact(geared):
    """手里有巨型九头蛇：合用的那条加分，说得出为什么。"""
    hand = Hand(copies={unit("Galio"): 1}, now=(3, 2))
    with_it = replace(hand, built=Counter([HYDRA]))
    score = lambda h: {line.comps[0].id: dict(zip(FACTORS, line.scores))["神器"] for line in lines(geared, h)}  # noqa: E731
    assert not any(score(hand).values()) and score(with_it)[DRAVEN] > .4 > 0 > score(with_it)[THRESH]
    assert [follow(geared, h).routes[0].comp.id for h in (hand, with_it)] == [THRESH, DRAVEN]
    route = geared.route(geared.snap.comp(DRAVEN), with_it, (), 0.0, ready=True)
    assert because(geared, hand, with_it, geared.snap.comp(THRESH), route) == "有 巨型九头蛇 给 卡莎 带，这条路强很多"


# ---- 给谁带 ----------------------------------------------------------------------


def test_who_wears_it(bench):
    at = lambda *a, **k: said(T.wearing, bench("3-5", *a, **k))  # noqa: E731
    assert at("Kaisa Braum Draven", [HYDRA], [DRAVEN, THRESH]) == ["巨型九头蛇：给 卡莎 带正合适"]
    assert at("Draven Braum", [HYDRA], [DRAVEN, THRESH]) == ["巨型九头蛇：最后给 卡莎 带正合适，先给 德莱文 用着"]
    assert at("Draven Braum", [DAWN], [DRAVEN, THRESH]) == ["密银黎明：给 德莱文 带，不太合，锤石那条给 烬 正合适"]
    assert at("Draven Braum", [DAWN], [QIYANA, THRESH]) == ["密银黎明：首选没什么人带它，锤石那条给 烬 带正合适，先给 德莱文 用着"]
    assert at("Draven Braum", [BLADE], [DRAVEN, THRESH]) == ["投机者之刃：列着的几条路都没什么人带它"]
    assert at("Draven Braum", ["DA_InfinityEdge", "DA_Component_BFSword"], [DRAVEN]) == []            # 普通的照推荐出装说，不在这儿


def test_not_given_to_someone_it_does_not_suit(bench):
    """最后归坦克的先给主坦，归输出的先给主 C；物理的不给法术主 C。"""
    at = lambda on, item: said(T.wearing, bench("3-5", on, [item], [THRESH]))[0]  # noqa: E731
    assert at("Draven Braum", HYDRA) == "巨型九头蛇：最后给 奎桑提 带，先给 布隆 用着"
    assert at("Lulu Braum", DAWN) == "密银黎明：最后给 烬 带正合适" and at("Lulu Braum", FOCUS) == "视界专注：最后给 弗拉基米尔 带，先给 璐璐 用着"


def test_an_emblem_that_opens_a_trait_right_now(bench, geared):
    """现在戴上就多开一档的写出来；场上的人本来就有这个羁绊的不用戴。"""
    at = lambda on, item, **k: said(T.wearing, bench("3-5", on, [item], [THRESH], **k))[0]  # noqa: E731
    assert at("Vladimir Braum Annie", MOSHER) == "舞者纹章：最后给 烬 带正合适，先给 弗拉基米尔 用着"
    assert at("Vladimir Braum", ARCANIST) == "法师纹章：列着的几条路都没什么人带它。现在戴上就能开 法师 2"
    assert at("Draven Braum", ARCANIST) == "法师纹章：列着的几条路都没什么人带它"
    assert G.given(geared.snap, ARCANIST) == "DA_Arcanist19" and G.given(geared.snap, HYDRA) == ""


def test_a_radiant_item_is_known_only_when_just_picked(bench):
    """光明装备在装备栏里看着和普通的一样：从锻造器里选的才知道是光明的。"""
    s = bench("4-5", "Jhin Thresh", ["DA_InfinityEdge"], [THRESH])
    assert said(T.wearing, s) == []
    picked = SimpleNamespace(kind="item", picked=SHINY_EDGE)
    assert said(T.wearing, replace(s, now=replace(s.now, picks=(picked,)))) == ["光明版无尽之刃：给 烬 带正合适"]


# ---- 几选一 ----------------------------------------------------------------------


@pytest.fixture
def choose(geared):
    def make(stage: str, on: str, shown: list[str], routes: list[str], **more) -> Choice | None:
        s, board = scene(geared, stage, on=on, routes=routes, choice={"kind": "item", "cards": shown}, **more), units(on)
        return Picks(geared).look(replace(s, stand=SimpleNamespace(units=board, carry=board[0], tank=board[1])))

    return make


def texts(choice: Choice) -> dict[str, str]:
    return {c.id: c.text for c in choice.cards}


def test_which_artifact_to_take(choose):
    mine, theirs = (choose("2-7", "Draven Braum", [HYDRA, DAWN, FOCUS], [first]) for first in (DRAVEN, THRESH))
    assert (mine.kind, mine.best, theirs.best, mine.swap) == ("装备", HYDRA, DAWN, ())
    assert texts(mine) == {HYDRA: "正合首选的 卡莎", DAWN: "首选的 德莱文 能带，不太合", FOCUS: "首选的 斯维因 能带，不太合"}
    assert texts(theirs)[FOCUS] == "首选的 弗拉基米尔 也能带"
    both = choose("2-7", "Draven Braum", [HYDRA, DAWN], [DRAVEN, THRESH])
    assert texts(both) == {HYDRA: "正合首选的 卡莎", DAWN: "首选的 德莱文 能带，不太合，正合锤石那条的 烬"} and both.about == ("装备", HYDRA, DAWN)
    assert texts(choose("2-7", "Draven Braum", [BLADE], [DRAVEN]))[BLADE] == "列着的几条路用不太上"


def test_which_emblem_to_take(choose):
    seen = choose("3-7", "Vladimir Thresh", [HITMAKER, MOSHER, ARCANIST], [THRESH])
    assert seen.best == MOSHER and texts(seen) == {HITMAKER: "首选的 烬 也能带", MOSHER: "正合首选的 烬", ARCANIST: "现在戴上就能开 法师 2"}


def test_which_whole_item_or_part_to_take(choose, geared):
    """成装看推荐出装里还缺不缺：已经有了的那件不再要。散件看再拿一个能合出什么。冠冕走哪条路都要。"""
    edge, whisper = "DA_InfinityEdge", "DA_LastWhisper"
    whole = choose("3-7", "Draven Braum", [edge, whisper, "DA_RedBuff"], [DRAVEN])
    assert whole.best == edge and texts(whole)[edge] == "首选的 德莱文 要" and texts(whole)["DA_RedBuff"] == "列着的几条路用不太上"
    had = choose("3-7", "Draven Braum", [edge, whisper], [DRAVEN], built=[edge])
    assert had.best == whisper and {c.id: c.score for c in had.cards}[edge] < {c.id: c.score for c in whole.cards}[edge]
    assert choose("3-7", "Draven Braum", [edge, "DA_TacticiansCrown"], [DRAVEN]).best == "DA_TacticiansCrown"
    parts = choose("3-7", "Draven Braum", [f"DA_Component_{p}" for p in ("BFSword", "ChainVest", "SparringGloves")], [DRAVEN], parts="BFSword")
    assert parts.best == "DA_Component_SparringGloves" and texts(parts)["DA_Component_SparringGloves"] == "合 无尽之刃，首选要"


def test_nothing_listed_nothing_to_compare(choose):
    assert choose("3-7", "Draven Braum", ["DA_没见过"], [DRAVEN]) is None
