"""散件怎么用（dev/forge.py）：先合摇摆装备，破甲、重伤缺了补上、有了不再合，散件先看消化不消化得了；
合好的装备、手里的神器怎么改选路（dev/follow.py）。

四个阵容里，花式射手德莱文当物理的，非主流奇亚娜当法系的：出什么装备是编的。"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace

import pytest

from test_tft_coach import said, scene
from tft_fake import ASHE, DRAVEN, QIYANA, THRESH, details, planner, snap  # noqa: F401
from tft_helper import itemplan
from tft_helper.dev import follow as F
from tft_helper.dev import tips as T
from tft_helper.dev.coach import Coach, because
from tft_helper.dev.forge import Forge
from tft_helper.dev.picks import Picks
from tft_helper.dev.routes import MIN_SHARE, Hand, Planner
from vod_fake import item, unit, units

EDGE, WHISPER, RAGEBLADE, SHROUD, HYDRA = "DA_InfinityEdge", "DA_LastWhisper", "DA_GuinsoosRageblade", "DA_Evenshroud", "DA_Artifact_TitanicHydra"
GAUNTLET, MORELLO, VOID, HAT = "DA_JeweledGauntlet", "DA_Morellonomicon", "DA_VoidStaff", "DA_RabadonsDeathcap"
STONE, SUNFIRE, REDBUFF = "DA_GargoyleStoneplate", "DA_SunfireCape", "DA_RedBuff"
PHYSICAL = {EDGE: 1.0, WHISPER: .8, RAGEBLADE: .6, STONE: .8, SUNFIRE: .7, "DA_Deathblade": .5}
MAGIC = {GAUNTLET: 1.0, VOID: .8, MORELLO: .8, HAT: .5, STONE: .8}
BOW, SWORD, GLOVES, ROD, VEST, CLOAK, BELT, TEAR = (item(n) for n in ("RecurveBow", "BFSword", "SparringGloves", "NeedlesslyLargeRod", "ChainVest", "NegatronCloak", "GiantsBelt", "TearOfTheGoddess"))


def making(raw: dict, items: dict[str, float], *more: dict) -> dict:
    rows = [{"itemNames": i, "pcnt": rate, "count": 1000, "avg": 4.2} for i, rate in items.items()]
    return {"results": {**raw["results"], "itemNames": [*rows, *more]}}


@pytest.fixture(scope="module")
def outfits(details) -> dict[str, dict]:  # noqa: F811
    """物理的德莱文、法系的奇亚娜。德莱文那个阵容有了巨型九头蛇强很多，别的神器都差不多。"""
    hydra, focus = ({"itemNames": i, "pcnt": .1, "count": count, "avg": avg, "units": [{"units": unit(who), "item_pick": .6}]}
                    for i, count, avg, who in ((HYDRA, 3000, 3.0, "Kaisa"), ("DA_Artifact_HorizonFocus", 60000, 4.2, "Evelynn")))
    return {**details, DRAVEN: making(details[DRAVEN], PHYSICAL, hydra), QIYANA: making(details[QIYANA], MAGIC, focus)}


@pytest.fixture(scope="module")
def forged(snap, outfits) -> Planner:  # noqa: F811
    return Planner(snap, outfits)


@pytest.fixture(scope="module")
def rare(snap, outfits) -> Planner:  # noqa: F811
    """平时没什么人玩德莱文那个阵容。"""
    return Planner(replace(snap, comps=tuple(replace(c, share=MIN_SHARE / 2) if c.id == DRAVEN else c for c in snap.comps)), outfits)


@pytest.fixture
def forge(forged):
    """forge({阵容: 机会}, 散件……, built=[合好的], at=(3, 2))"""
    def make(chances: dict[str, float], *parts: str, built=(), at=(3, 2), loose=None) -> Forge:
        return Forge(forged, [(forged.snap.comp(i), p) for i, p in chances.items()], Counter(built), Counter(parts), Counter(parts if loose is None else loose), at)

    return make


def made(found) -> list[str]:
    return [w.item for w in found]


# ---- 合哪件 ----------------------------------------------------------------------


def test_items_every_route_uses_come_first(forge):
    """路还没定：石像鬼哪条路都要，排在只有物理要的无尽前面；定了走物理，又是无尽在前。"""
    parts = SWORD, GLOVES, VEST, CLOAK
    open_, settled = forge({DRAVEN: .6, QIYANA: .4}, *parts), forge({DRAVEN: 1.0}, *parts)
    assert made(open_.best(open_.loose)) == [STONE, EDGE] and made(settled.best(settled.loose)) == [EDGE, STONE]
    assert open_.worth(EDGE).fits == pytest.approx(.6) and open_.worth(STONE).fits == 1.0
    assert forge({QIYANA: 1.0}).worth(EDGE).value == 0.0


def test_the_best_set_is_not_the_best_single(forge):
    """散件要一起配：大棒、眼泪、拳套、弓能合珠光加虚空，不能先拿走大棒和弓合了鬼索，剩下的没用。"""
    f = forge({DRAVEN: .5, QIYANA: .5}, ROD, TEAR, GLOVES, BOW)
    pairs = made(f.best(f.loose))
    assert sum(f.worth(i).value for i in pairs) >= f.worth(RAGEBLADE).value and set(pairs) in ({GAUNTLET, VOID}, {WHISPER, "DA_ArchangelsStaff"})
    assert forge({DRAVEN: 1.0}, SWORD).best({SWORD: 1}) == [] and len(f.best({ROD: 1, GLOVES: 1, BOW: 1})) == 1          # 单数个的，剩一个


def test_each_effect_is_wanted_once(forge):
    """没有的先补上，有了的再合一件算白费；一起合的几件里也只有一件。"""
    f = forge({DRAVEN: 1.0}, BOW, GLOVES)
    assert f.missing == (itemplan.SUNDER, itemplan.ANTI_HEAL) and f.worth(WHISPER).lacks == itemplan.SUNDER
    late, early = forge({DRAVEN: 1.0}, at=(4, 2)).worth(WHISPER).value, forge({DRAVEN: 1.0}, at=(2, 2)).worth(WHISPER).value
    assert late > f.worth(WHISPER).value > early                                                     # 越往后越急
    has = forge({DRAVEN: 1.0}, CLOAK, BELT, built=[WHISPER])
    assert has.missing == (itemplan.ANTI_HEAL,) and has.worth(SHROUD).spare == itemplan.SUNDER and has.worth(SHROUD).value == 0
    two = forge({DRAVEN: 1.0}, BOW, BOW, VEST, BELT)
    assert [two.planner.effects.get(w.item) for w in two.best(two.loose) if w.value].count(itemplan.ANTI_HEAL) == 1
    assert forge({QIYANA: 1.0}).missing == (itemplan.SHRED, itemplan.ANTI_HEAL)                       # 法系要的是破魔抗


def test_what_is_short(forge):
    """差得最少的那件；一样时，这条路出得多的那件。"""
    f = forge({DRAVEN: 1.0}, BOW)
    assert f.short(itemplan.SUNDER) == (WHISPER, (GLOVES,)) and f.short(itemplan.ANTI_HEAL) == (REDBUFF, (BOW,))
    assert forge({DRAVEN: 1.0}).short(itemplan.ANTI_HEAL)[0] == SUNFIRE


# ---- 散件消化得了吗 --------------------------------------------------------------


def test_a_part_only_one_item_needs_soon_becomes_too_many(forge, forged):
    """物理的路一局用不上几个大棒：手里有了一个，后面还会再掉，就别再拿；法系的路不怕多。"""
    comp = forged.snap.comp(DRAVEN)
    assert forged.takes(comp, ROD)[0] == pytest.approx(.6) and forged.takes(comp, ROD)[1] == 0
    assert forged.takes(comp, SWORD)[:2] == (1.0, pytest.approx(.5)) and forged.takes(comp, SWORD)[2] == pytest.approx(.5)      # 死亡之刃一件要两把
    first, second = forge({DRAVEN: 1.0}, at=(2, 3)), forge({DRAVEN: 1.0}, ROD, at=(2, 3))
    assert first.digest(ROD) < first.digest(SWORD) and second.digest(ROD) == 0 < first.digest(ROD)
    assert ROD in second.poor and ROD not in forge({QIYANA: 1.0}, ROD, at=(2, 3)).poor
    assert forge({DRAVEN: 1.0}, built=[RAGEBLADE], at=(2, 3)).digest(ROD) == 0                      # 合进装备里的也算拿过
    assert first.digest(ROD) < forge({DRAVEN: 1.0}, at=(4, 3)).digest(ROD)                           # 越往后，再掉的越少


def test_the_rod_for_one_item_is_not_worth_it(forge):
    """手里有一把弓：大棒马上能合鬼索，可是别的散件更消化得了，排在后面；路是法系的，大棒在前。"""
    order = lambda f: [w.part for w in f.wants]  # noqa: E731
    physical, magic = forge({DRAVEN: 1.0}, BOW, at=(2, 3)), forge({QIYANA: 1.0}, TEAR, at=(2, 3))
    assert order(physical)[0] == GLOVES and order(physical).index(ROD) > 2
    assert physical.wants[0].item == WHISPER and order(magic).index(ROD) < 3
    assert {w.part: w.item for w in physical.wants}[ROD] == RAGEBLADE


def test_emblems_and_crowns(forge, forged):
    """冠冕走哪条路都要；纹章看走那条路的人带着它好不好。铲子和锅不会被说成消化不了。"""
    spatula, pan = item("Spatula"), item("FryingPan")
    f = forge({THRESH: 1.0}, spatula, spatula, pan, CLOAK)
    assert "DA_TacticiansCrown" in made(f.best({spatula: 2})) and made(f.best({pan: 1, CLOAK: 1})) == ["DA_Mosher19_Emblem"]
    assert f.worth("DA_Mosher19_Emblem").value > f.worth("DA_Virtuosos19_Emblem").value and not {spatula, pan} & set(f.poor)


# ---- 提醒 ------------------------------------------------------------------------


def test_what_to_craft_is_said_with_the_cost(forged):
    """几条路都要的在前；路还没定时，写出合了哪条路就用不上，叫人先合摇摆的。"""
    s = lambda parts, routes, **more: scene(forged, "3-2", on="Draven Braum", parts=parts, routes=routes, **more)  # noqa: E731
    (text,) = said(T.crafting, s("BFSword SparringGloves ChainVest NegatronCloak", [DRAVEN, QIYANA]))
    assert text.startswith("能合 石像鬼石板甲（几条路都要") and "无尽之刃（首选要，给 德莱文 带，奇亚娜那条用不上）" in text and text.endswith("。路还没定，先合 石像鬼石板甲")
    (alone,) = said(T.crafting, s("BFSword SparringGloves", [DRAVEN, QIYANA]))
    assert alone.endswith("。路还没定，不缺战力就先等等")
    (settled,) = said(T.crafting, s("BFSword SparringGloves", [DRAVEN]))
    assert settled == "能合 无尽之刃（首选要，给 德莱文 带）"
    assert said(T.crafting, s("NeedlesslyLargeRod NeedlesslyLargeRod", [DRAVEN])) == []                # 首选用不上的不说


def test_a_missing_effect_is_brought_up(forged):
    """三阶段起还没有破甲的、四阶段起还没有重伤的：合得出的先合，差一个散件的说差什么，差两个的四阶段再说；有了就不提。"""
    s = lambda stage, parts="", **more: scene(forged, stage, on="Draven Braum", parts=parts, routes=[DRAVEN], **more)  # noqa: E731
    (text,) = said(T.crafting, s("3-2", "RecurveBow SparringGloves"))
    assert text.startswith("能合 最后的轻语（还没有破甲")
    assert said(T.lacking, s("3-2", "RecurveBow")) == ["还没有破甲：再来 拳套 就能合 最后的轻语"]
    assert said(T.lacking, s("4-1", "RecurveBow")) == ["还没有破甲：再来 拳套 就能合 最后的轻语；还没有重伤：再来 反曲之弓 就能合 红霸符"]
    assert said(T.lacking, s("3-2")) == [] and said(T.lacking, s("2-6", "RecurveBow")) == []
    assert said(T.lacking, s("4-1")) == ["还没有破甲：差 反曲之弓、拳套 就能合 最后的轻语；还没有重伤：差 锁子甲、巨人腰带 就能合 日炎斗篷"]
    assert said(T.lacking, s("4-1", "RecurveBow", built=[SUNFIRE])) == ["还没有破甲：再来 拳套 就能合 最后的轻语"]
    assert said(T.lacking, s("4-1", built=[SUNFIRE, SHROUD])) == []
    assert said(T.lacking, s("3-7", "RecurveBow", built=[WHISPER])) == []
    parts = "BFSword SparringGloves"
    assert said(T.crafting, s("3-2", parts)) == ["能合 无尽之刃（首选要，给 德莱文 带）"]
    assert said(T.lacking, s("3-2", parts)) == ["还没有破甲：再来 反曲之弓 就能合 最后的轻语（和 无尽之刃 抢 拳套）"]          # 只有一个拳套
    assert said(T.lacking, s("3-2", parts + " SparringGloves")) == ["还没有破甲：再来 反曲之弓 就能合 最后的轻语"]
    (one,) = T.lacking(s("4-1", "RecurveBow", built=[WHISPER]))
    assert (one.kind, one.items) == ("缺", (REDBUFF,))


def test_parts_not_to_take_at_the_carousel(forged):
    s = scene(forged, "2-3", on="Draven Braum", parts="NeedlesslyLargeRod", routes=[DRAVEN])
    (text, *_) = said(T.wishes, s)
    assert text.startswith("散件想要 ") and "大棒（合" not in text and "；别拿 " in text and "无用大棒" in text.split("；别拿 ")[1]
    assert text.endswith("后面还会再掉")


# ---- 锻造器 ----------------------------------------------------------------------


def test_whole_items_that_would_double_an_effect(forged):
    def choose(stage: str, shown: list[str], **more):
        s = scene(forged, stage, on="Draven Braum", routes=[DRAVEN], choice={"kind": "item", "cards": shown}, **more)
        return Picks(forged).look(s)

    missing, had = choose("4-2", [SHROUD, EDGE]), choose("4-2", [WHISPER, SHROUD, "DA_Deathblade"], built=[WHISPER])
    assert {c.id: c.text for c in missing.cards}[EDGE] == "首选的 德莱文 要"
    texts = {c.id: c.text for c in had.cards}
    assert texts[SHROUD] == texts[WHISPER] == "已经有破甲了，再拿一件白费" and had.best == "DA_Deathblade"
    first = choose("4-2", [WHISPER, "DA_Deathblade"])
    assert first.best == WHISPER and {c.id: c.text for c in first.cards}[WHISPER].startswith("还没有破甲，先补上，首选")
    rods = choose("3-3", [ROD, SWORD], parts="NeedlesslyLargeRod")
    assert rods.best == SWORD and {c.id: c.text for c in rods.cards}[ROD] == "合掉的也算，已经够多了，后面还会再掉"


def test_an_artifact_can_be_worth_turning_to(forged):
    """列着的路里没有它，可是它就靠这件神器吃分：说可以改走。"""
    s = replace(scene(forged, "2-1", on="Nasus KSante", routes=[THRESH], choice={"kind": "item", "cards": [HYDRA, "DA_Artifact_GamblersBlade"]}),
                chances=((forged.snap.comp(THRESH), .7), (forged.snap.comp(DRAVEN), .3)))
    choice = Picks(forged).look(s)
    assert choice.best == HYDRA and "选了可以改走 花式射手 德莱文，它有了这件强很多" in {c.id: c.text for c in choice.cards}[HYDRA]
    far = Picks(forged).look(replace(s, chances=((forged.snap.comp(THRESH), .999), (forged.snap.comp(DRAVEN), .001))))
    assert "改走" not in {c.id: c.text for c in far.cards}[HYDRA]


# ---- 选路 ------------------------------------------------------------------------


def test_built_items_a_route_cannot_use_count_against_it(forged):
    """合了两件物理装：法系的路要扣分，越多扣得越快；肉装哪条路都用，不扣。"""
    def score(*built: str) -> dict[str, float]:
        hand = Hand(built=Counter(built), on=frozenset(units("Nasus KSante")), now=(3, 2))
        return {line.comps[0].id: dict(zip(F.FACTORS, line.scores))["用不上的装备"] for line in F.lines(forged, hand)}

    one, two = score(EDGE), score(EDGE, WHISPER)
    assert one[DRAVEN] == two[DRAVEN] == 0 and one[QIYANA] == -1 and two[QIYANA] == pytest.approx(-(2 + F.MORE * 2))
    assert not any(score(STONE).values()) and score(EDGE, EDGE)[DRAVEN] < 0                             # 第二把无尽也用不上
    assert score("DA_InfinityEdgeRadiant") == one                                                         # 光明装备算普通的


def test_the_route_that_cannot_use_them_drops_out(forged):
    on = frozenset(units("Qiyana Evelynn"))
    hands = [Hand(built=Counter(built), on=on, now=(3, 1)) for built in ((), (EDGE, WHISPER))]
    before, after = (F.follow(forged, h) for h in hands)
    assert before.routes[0].comp.id == QIYANA != after.routes[0].comp.id
    magic, physical = forged.snap.comp(QIYANA), next(r for r in after.routes if r.comp.id == DRAVEN)
    assert because(forged, hands[0], hands[1], magic, physical) in ("合好的 无尽之刃、最后的轻语 在 非主流 奇亚娜 里用不上，它用得上", "无尽之刃、最后的轻语 正合它用")


def test_chances_look_past_the_three_listed(forged):
    """每条还走得了的路都有机会，加起来是 1；二阶段就被指着的那条最大。"""
    hand = Hand(on=frozenset(units("Qiyana")), now=(2, 5))
    advice = F.follow(forged, hand)
    found = F.chances(advice.ranked)
    assert sum(p for _, p in found) == pytest.approx(1) and [p for _, p in found] == sorted((p for _, p in found), reverse=True)
    assert len(found) == 4 > len(advice.routes) and F.chances(()) == ()
    built = F.chances(F.follow(forged, replace(hand, built=Counter([EDGE]))).ranked)
    assert found[0][0].id == QIYANA == built[-1][0].id and built[-1][1] < .1                             # 合了物理的，法系那条就悬了
    flat = dict((c.id, p) for c, p in F.chances(advice.ranked, 100.0))
    assert max(flat.values()) - min(flat.values()) < .1                                                   # 分得越开，越当谁都有可能
    trait = next(t for t in forged.snap.comp(ASHE).name_ids if t in forged.snap.traits)
    led = F.follow(forged, Hand(built=Counter([EDGE]), now=(2, 5), toward=frozenset([trait]), led=frozenset([trait])))
    assert F.chances(led.ranked)[0][0].id == led.routes[0].comp.id == ASHE


def test_an_artifact_brings_in_a_route_few_play(rare):
    """平时没什么人玩、不列的阵容，手里正好有它要的神器就列；预计名次也照好了以后的算。"""
    comp, hand = rare.snap.comp(DRAVEN), Hand(on=frozenset(units("Draven Braum")), now=(3, 2))
    with_it = replace(hand, built=Counter([HYDRA]))
    assert rare.lift(comp, HYDRA) > .4 and comp not in rare.within(hand) and comp in rare.within(with_it)
    assert DRAVEN not in [r.comp.id for r in F.follow(rare, hand).routes]
    advice = F.follow(rare, with_it)
    assert advice.routes[0].comp.id == DRAVEN and advice.routes[0].place == pytest.approx(comp.avg + advice.routes[0].crowd - rare.lift(comp, HYDRA))
    assert rare.lift(rare.snap.comp(THRESH), HYDRA) < 0                                                   # 没什么人带它的，多一件的好处也没有


def test_the_card_says_what_the_items_mean(forged, rare):
    """卡片上写合好的哪几件这条路用不上；手里有它刚需的神器，写强很多。"""
    why = pytest.importorskip("tft_helper.dev.routes_page", reason="没有可用的 Qt", exc_type=ImportError).card_why_html
    bare = Hand(on=frozenset(units("Qiyana Evelynn")), now=(3, 1))
    dressed = replace(bare, built=Counter((EDGE, WHISPER)))
    magic, physical = F.follow(forged, bare).routes[0], next(r for r in F.follow(forged, dressed).routes if r.comp.id == DRAVEN)
    assert magic.comp.id == QIYANA and "合好的 无尽之刃、最后的轻语 它用不上" in why(forged, dressed, magic) and "用不上" not in why(forged, dressed, physical)
    hand = Hand(on=frozenset(units("Draven Braum")), now=(3, 2), built=Counter([HYDRA]))
    assert "有 巨型九头蛇，强很多" in why(rare, hand, F.follow(rare, hand).routes[0])

