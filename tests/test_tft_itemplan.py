"""按散件和已经合好的装备推荐阵容、分散件（tft_helper.itemplan）。数据是 tests/fixtures/metatft 里的真实数据（4 个常见阵容）。"""

from __future__ import annotations

from tft_fake import snap  # noqa: F401  （fixture）
from tft_helper import itemplan

BF = "DA_Component_BFSword"
GLOVES = "DA_Component_SparringGloves"
BOW = "DA_Component_RecurveBow"
BELT = "DA_Component_GiantsBelt"
ROD = "DA_Component_NeedlesslyLargeRod"
VEST = "DA_Component_ChainVest"
CLOAK = "DA_Component_NegatronCloak"
TEAR = "DA_Component_TearOfTheGoddess"
IE = "DA_InfinityEdge"
LW = "DA_LastWhisper"
GARGOYLE = "DA_GargoyleStoneplate"
MORELLO = "DA_Morellonomicon"
WARMOG = "DA_WarmogsArmor"

THRESH, ASHE, QIYANA, DRAVEN = "431004", "431000", "431010", "431022"


def test_generic_items_are_anti_heal_and_tank_items(snap):
    generic = itemplan.generic_items(snap)
    assert generic[MORELLO] == itemplan.ANTI_HEAL       # 说明里有“重伤”
    assert generic["DA_RedBuff"] == itemplan.ANTI_HEAL
    assert generic[GARGOYLE] == itemplan.TANK            # 推荐出装里基本是坦克在带
    assert generic[WARMOG] == itemplan.TANK
    assert IE not in generic and LW not in generic
    assert all(snap.items[i].kind == "craftable" for i in generic)


def test_main_carry_and_tank_come_from_builds(snap):
    assert itemplan.main_units(snap, snap.comp(THRESH)) == ("DA_Jhin19", "DA_Thresh19")
    assert itemplan.main_units(snap, snap.comp(ASHE)) == ("DA_Ashe19", "DA_Annie19")
    assert itemplan.main_units(snap, snap.comp(DRAVEN)) == ("DA_Draven19", "DA_Braum19")


def test_needs_weights_follow_item_rate_and_copies(snap):
    needs = itemplan.comp_needs(snap, snap.comp(ASHE))
    gargoyles = [n for n in needs if n.item == GARGOYLE and n.unit == "DA_Annie19"]
    # 主坦安妮带两件石像鬼：阵容里平均每局 1.41 件，第二件算 0.41
    assert [round(n.weight, 2) for n in gargoyles] == [1.41, 0.41]
    assert all(n.core and n.generic for n in gargoyles)
    ie = next(n for n in needs if n.item == IE)
    assert ie.core and not ie.generic and ie.unit == "DA_Ashe19" and ie.key
    # 推荐出装里没有、阵容常出的（锤石阵容的冕卫）：没写谁带，不是核心
    crown = next(n for n in itemplan.comp_needs(snap, snap.comp(THRESH)) if n.item == "DA_Crownguard")
    assert crown.unit == "" and not crown.core


def test_infinity_edge_recommends_comps_whose_main_carry_wants_it(snap):
    advice = itemplan.recommend(snap, {BF: 1, GLOVES: 1})
    ids = [p.comp.id for p in advice.good]
    assert set(ids) == {THRESH, ASHE, DRAVEN}          # 奇亚娜不用无尽
    for plan in advice.good:
        assert [n.item for n in plan.craft] == [IE]
        assert plan.craft[0].unit == plan.carry and plan.role(plan.carry) == "主 C"
    # 合得出的差不多时，强的阵容（平均名次好）在前
    assert [p.rank for p in advice.good] == sorted((p.rank for p in advice.good), reverse=True)


def test_generic_items_alone_do_not_pick_a_comp(snap):
    advice = itemplan.recommend(snap, {VEST: 1, CLOAK: 1})
    assert advice.good == ()
    assert [s.item for s in advice.slams] == [GARGOYLE]   # 提示先合过渡装
    assert advice.slams[0].kind == itemplan.TANK


def test_keeps_the_component_for_a_core_item(snap):
    plan = itemplan.plan_comp(snap, snap.comp(THRESH), {BF: 1, GLOVES: 1, BOW: 1})
    assert [n.item for n in plan.craft] == [IE]
    assert len(plan.keep) == 1
    keep = plan.keep[0]
    assert (keep.have, keep.missing, keep.need.item, keep.need.unit) == (BOW, GLOVES, LW, "DA_Jhin19")
    assert plan.spare == () and plan.slam == ()


def test_leftover_components_make_transitional_items(snap):
    # 艾希：无尽给主 C；两条腰带艾希阵容不急着要（狂徒只有塔里克偶尔带），合成狂徒当过渡装
    plan = itemplan.plan_comp(snap, snap.comp(ASHE), {BF: 1, GLOVES: 1, BELT: 2})
    assert [n.item for n in plan.craft] == [IE]
    assert [(s.item, s.kind) for s in plan.slam] == [(WARMOG, itemplan.TANK)]
    assert plan.slam[0].unit == "DA_Taric19"
    assert plan.spare == ()


def test_built_items_count_and_unused_ones_are_listed(snap):
    # 已经合了莫雷洛和狂徒（过渡装），手里还有大剑、拳套
    plan = itemplan.plan_comp(snap, snap.comp(THRESH), {BF: 1, GLOVES: 1}, {MORELLO: 1, WARMOG: 1})
    assert [n.item for n in plan.done] == [MORELLO]        # 锤石阵容的弗拉基米尔带莫雷洛
    assert plan.done[0].unit == "DA_Vladimir19"
    assert plan.unused == (WARMOG,)
    assert [n.item for n in plan.craft] == [IE]
    assert plan.recommended
    # 只有过渡装、没有散件：看不出玩什么
    advice = itemplan.recommend(snap, {}, {MORELLO: 1, WARMOG: 1})
    assert advice.good == () and advice.slams == ()


def test_built_core_item_recommends_without_components(snap):
    advice = itemplan.recommend(snap, {}, {IE: 1})
    assert {p.comp.id for p in advice.good} == {THRESH, ASHE, DRAVEN}
    assert all(p.done[0].item == IE and p.craft == () for p in advice.good)


def test_close_comps_when_one_component_is_missing(snap):
    advice = itemplan.recommend(snap, {BF: 1, BOW: 1})
    assert advice.good == ()
    assert advice.close, "差一个散件的阵容"
    for plan in advice.close:
        assert any(r.need.key for r in plan.keep)


def test_two_copies_of_the_same_component(snap):
    # 奇亚娜的正义之手常做两件：两个眼泪两个拳套就合两件
    plan = itemplan.plan_comp(snap, snap.comp(QIYANA), {TEAR: 2, GLOVES: 2})
    assert [n.item for n in plan.craft] == ["DA_HandOfJustice", "DA_HandOfJustice"]
    assert plan.recommended


# ---- 破甲、破魔抗、重伤不叠加 ----------------------------------------------------

REDBUFF, SUNFIRE, EVENSHROUD, SPARK = "DA_RedBuff", "DA_SunfireCape", "DA_Evenshroud", "DA_IonicSpark"


def test_effects_come_from_the_descriptions(snap):
    found = itemplan.effects(snap)
    kinds = {kind: {i for i, k in found.items() if k == kind and snap.items[i].kind == "craftable"} for kind in itemplan.EFFECTS}
    assert kinds == {
        itemplan.SUNDER: {LW, EVENSHROUD}, itemplan.SHRED: {SPARK, "DA_VoidStaff"}, itemplan.ANTI_HEAL: {MORELLO, REDBUFF, SUNFIRE},
    }
    assert itemplan.ordinary("DA_LastWhisperRadiant") == LW and itemplan.ordinary(LW) == LW
    assert itemplan.had(found, {"DA_LastWhisperRadiant": 1, MORELLO: 0, IE: 1}) == {itemplan.SUNDER}          # 光明装备也算


def test_one_item_of_each_effect_is_enough(snap):
    # 锤石阵容要莫雷洛；两把弓还能合红霸符，可是都是重伤，只叫人合一件
    plan = itemplan.plan_comp(snap, snap.comp(THRESH), {BELT: 1, ROD: 1, BOW: 2})
    assert [n.item for n in plan.craft] == [MORELLO]
    assert plan.slam == () and [k.need.item for k in plan.keep] == [LW]                 # 弓留着等最后的轻语
    # 已经有最后的轻语：薄暮法袍也是破甲，不叫人合，也不留着散件等它
    alone = itemplan.plan_comp(snap, snap.comp(QIYANA), {CLOAK: 1, BELT: 1})
    assert [n.item for n in alone.craft] == [EVENSHROUD]
    after = itemplan.plan_comp(snap, snap.comp(QIYANA), {CLOAK: 1, BELT: 1}, {LW: 1})
    assert after.craft == () and EVENSHROUD not in {s.item for s in after.slam}
    assert EVENSHROUD not in {k.need.item for k in itemplan.plan_comp(snap, snap.comp(QIYANA), {CLOAK: 1}, {LW: 1}).keep}


def test_transitional_items_do_not_double_an_effect(snap):
    """不看阵容、只合过渡装的时候也一样：有了重伤，剩下的散件别再合一件。"""
    assert [s.item for s in itemplan.recommend(snap, {VEST: 1, BELT: 1}).slams] == [SUNFIRE]
    assert itemplan.recommend(snap, {VEST: 1, BELT: 1}, {REDBUFF: 1}).slams == ()
    assert itemplan.recommend(snap, {VEST: 1, BELT: 1}, {"DA_MorellonomiconRadiant": 1}).slams == ()
    made = [s.item for s in itemplan.recommend(snap, {VEST: 1, BELT: 2, ROD: 1, BOW: 2}).slams]
    assert sum(itemplan.effects(snap).get(i) == itemplan.ANTI_HEAL for i in made) == 1
