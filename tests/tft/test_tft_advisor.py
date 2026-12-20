"""建议逻辑：升级节奏说明、散件合成、装备找阵容、按名字找阵容。"""

from __future__ import annotations

import pytest

from tft_helper import advisor
from tft_fake import snap  # noqa: F401  （fixture）

BF = "DA_Component_BFSword"
BOW = "DA_Component_RecurveBow"
GLOVES = "DA_Component_SparringGloves"


@pytest.mark.parametrize("raw, short", [("Fast 8", "速8"), ("Fast 9", "速9"), ("lvl 6", "6级D"), ("Standard", "标准"), ("", "?")])
def test_levelling_info(raw, short):
    assert advisor.levelling_info(raw)[0] == short


def test_craftable_needs_two_copies_for_doubles(snap):
    names = {c.item.name for c in advisor.craftable(snap, {BF: 1, GLOVES: 1})}
    assert names == {"无尽之刃"}
    names = {c.item.name for c in advisor.craftable(snap, {BF: 1, GLOVES: 2, BOW: 1})}
    assert names == {"无尽之刃", "窃贼手套", "最后的轻语", "巨人杀手"}
    assert advisor.craftable(snap, {BF: 1}) == []
    assert advisor.craftable(snap, {BF: 0, GLOVES: 0}) == []


def test_craftable_puts_emblems_last(snap):
    crafts = advisor.craftable(snap, {"DA_Component_Spatula": 1, BF: 1, GLOVES: 1})
    kinds = [c.item.kind for c in crafts]
    assert kinds == sorted(kinds, key=lambda k: k == "emblem")
    assert "emblem" in kinds


def test_builds_into(snap):
    names = [i.name for i in advisor.builds_into(snap, BF)]
    assert "无尽之刃" in names and "死亡之刃" in names
    assert all(BF in i.composition for i in advisor.builds_into(snap, BF))


def test_comps_for_items_prefers_carry_builds(snap):
    matches = advisor.comps_for_items(snap, ["DA_InfinityEdge", "DA_LastWhisper"])
    assert matches, "无尽 + 轻语应该能找到阵容"
    assert {m.comp.id for m in matches} >= {"431004", "431000"}
    top = matches[0]
    assert set(top.hits) <= {"DA_InfinityEdge", "DA_LastWhisper"}
    assert advisor.comps_for_items(snap, []) == []


def test_search_comps_by_unit_and_trait(snap):
    result = advisor.search_comps(snap, "锤石")
    assert result[0].comp.id == "431004"
    assert "DA_Thresh19" in result[0].hits
    # 两个词都命中的排前面
    result = advisor.search_comps(snap, "艾希 主宰")
    assert result[0].comp.id == "431000" and result[0].score == 2
    # 英文 id 也能搜
    assert advisor.search_comps(snap, "thresh")[0].comp.id == "431004"
    # 空查询 = 全部，按原顺序
    assert [m.comp.id for m in advisor.search_comps(snap, "  ")] == [c.id for c in snap.visible_comps()]
    assert advisor.search_comps(snap, "不存在的英雄") == []


def test_find_exact_first(snap):
    hits = advisor.find(snap, "锤石")
    assert hits[0] == ("unit", "DA_Thresh19", "锤石")
    assert advisor.find(snap, "无尽", ("item",))[0][2] == "无尽之刃"
    assert advisor.find(snap, "") == []
