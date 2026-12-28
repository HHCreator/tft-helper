"""海克斯分类：主类、细标注怎么来的，显示在哪。"""

from __future__ import annotations

import dataclasses

import pytest

from tft_fake import fake, snap  # noqa: F401 — fixture
from tft_helper.data import augtags as T
from tft_helper.ui import render


def raw(tags=(), manual=(), **more) -> dict:
    return {"apiName": "DA_BrandNew", "tags": [f"Augment.{t}" for t in tags], "manual_tags": list(manual), **more}


def labels(aug) -> str:
    return "/".join(aug.kinds) + "：" + " ".join(aug.details)


def test_known_augments(snap):
    """MetaTFT 的标签加推算，推算不对的用 FIXES。"""
    said = {
        "DA_CalculatedLoss": "经济：大量经济 要连败 持续经济 给刷新",
        "DA_EpicRolldown": "经济：大量经济 延迟经济 给刷新",
        "DA_CapitalGainsI": "经济：延迟经济",
        "DA_RollingForDays": "经济：给刷新",
        "DA_TheTraitTree": "装备：大量装备 纹章",
        "DA_RadiantRelic": "装备：优质装备",
        "DA_BeltSmith1": "装备：",
        "DA_AllThatShimmers": "装备/经济：优质装备 持续经济",
        "DA_HeartOfSteel": "装备/战力：延迟战力",
        "DA_NoScoutNoPivot": "战力：延迟战力",
        "DA_TheDrop": "战力：战斗后段",
        "DA_BoxingLessons": "战力：看站位",
        "DA_AugmentedPower": "特殊：换海克斯",
        "DA_19_IonicSparkPrismaticTour": "特殊：绑羁绊 做任务",
    }
    assert {i: labels(snap.augments[i]) for i in said} == said
    assert all(a.kinds for a in snap.augments.values())


def test_fixes_only_use_known_labels():
    for name, text in T.FIXES.items():
        words = text.split()
        assert words[0] in T.KINDS and set(words) <= {*T.KINDS, *T.DETAILS}, name
        assert len(set(words)) == len(words), name


def test_new_augments_are_labelled_from_tags_and_text():
    """换赛季出的新海克斯：不改代码也有主类和细标注。"""
    assert T.classify(raw(["Category.Economic"], ["econ"]), "获得40金币。") == (("经济",), ("大量经济",))
    assert T.classify(raw(["Category.Economic"], ["econ"]), "立刻获得5金币。在你到达8级时，获得20金币。") == (("经济",), ("延迟经济",))
    assert T.classify(raw(["Category.GrantsItems"], ["items", "econ"]), "获得1件随机神器和2金币。") == (("装备",), ("优质装备",))
    assert T.classify(raw(["Category.GrantsItems"], ["items", "econ"]), "获得4件随机基础装备和9金币。") == (("装备", "经济"), ("大量装备",))
    assert T.classify(raw((), ["combat", "scaling"]), "每次击杀永久获得1%物理加成。") == (("战力",), ("延迟战力",))
    assert T.classify(raw(["Category.Hero"], ["combat"]), "获得1个【凯南】。") == (("战力",), ("绑英雄",))
    assert T.classify(raw(["Category.Trait"], ["combat", "trait"], type="trait"), "") == (("战力",), ("绑羁绊",))
    assert T.classify(raw(["Category.RandomAugment"], ["econ", "misc"]), "获得1个随机黄金阶强化符文和5金币。") == (("特殊",), ("换海克斯", "随机"))
    # 数据里没有标签（接口改了）时不瞎猜
    assert T.classify({"apiName": "DA_BrandNew"}, "获得40金币。") == ((), ())


@pytest.mark.parametrize("desc, now, later", [
    ("获得24金币。", 24, 0),
    ("获得8金币和1经验值。", 9, 0),
    ("获得10次免费商店刷新。", 20, 0),
    ("获得2个1费弈子、2个2费弈子和1个3费弈子。", 9, 0),
    ("获得1个随机2星2费弈子和1金币。", 7, 0),
    ("在你到达9级时，提供27金币。", 0, 27),
    ("立刻以及接下来的3个回合开始时，获得7经验值。", 7, 21),
    ("立刻获得3金币。每回合获得1金币。", 3, T.ROUNDS),
])
def test_gold_worth(desc, now, later):
    assert T.gold_worth(desc) == (now, later)


def test_row_and_tooltip_explain_the_labels(snap):
    aug = snap.augments["DA_CalculatedLoss"]
    row = render.augment_row_html(aug)
    assert "经济" in row and "大量经济 · 要连败 · 持续经济 · 给刷新" in row
    tip = render.augment_tooltip(aug)
    assert "<b>要连败</b>：" + T.DETAILS["要连败"] in tip and aug.desc in tip
    plain = dataclasses.replace(aug, kinds=(), details=())
    assert "·" not in render.augment_row_html(plain)


def test_recommended_augments_are_grouped_by_kind(snap):
    comp = next(c for c in snap.comps if len(c.augments) > 1)
    ids = ["DA_CalculatedLoss", "DA_TheTraitTree", "DA_RollingForDays", "DA_NotInLookup"]
    comp = dataclasses.replace(comp, augments=tuple(dataclasses.replace(comp.augments[0], id=i, tier="S") for i in ids))
    html = render.augments_html(snap, comp)
    assert "经济 2 · 装备 1" in html
    econ, gear, unknown = html.split("<p")[2:]
    assert "存心失利" in econ and "D个痛快！" in econ and "羁绊树" in gear and "NotInLookup" in unknown
