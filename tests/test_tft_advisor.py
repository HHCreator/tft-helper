"""建议逻辑：升级节奏说明、散件合成、装备找阵容、按名字找阵容、站位、阵容代码、装备优先级。"""

from __future__ import annotations

import pytest

from tft_helper import advisor
from tft_fake import load, snap  # noqa: F401  （snap 是 fixture）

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


# ---------------------------------------------------------------------------
# 站位、阵容代码、要解锁的英雄
# ---------------------------------------------------------------------------

def _detail(name):
    from tft_fake import load
    from tft_helper.data.snapshot import parse_comp_detail

    return parse_comp_detail(load(f"comp_details_{name}"), name)


def _layout(snap, cells):
    """{英雄名字: (第几排, 第几格)}，第 0 排是第一排。"""
    return {snap.name(u): advisor.cell_row_col(c) for u, c in cells.items()}


def test_positions_match_metatft_board_for_fast8(snap):
    # 2026-12-20 网页“古典乐 锤石”的站位图：第一排 内瑟斯 锤石；第三排 奎桑提 弗拉基米尔 加里奥；
    # 最后一排 卢锡安（最左）梅尔 史密奇 烬（最右）
    cells = advisor.board_positions(snap, _detail("431004"), snap.comp("431004").units)
    assert _layout(snap, cells) == {
        "内瑟斯": (0, 2), "锤石": (0, 3),
        "奎桑提": (2, 2), "弗拉基米尔": (2, 3), "加里奥": (2, 4),
        "卢锡安": (3, 0), "梅尔": (3, 4), "史密奇": (3, 5), "烬": (3, 6),
    }
    assert len(set(cells.values())) == len(cells)


def test_positions_match_metatft_board_for_reroll(snap):
    # 网页“主宰 艾希”：扎克最常站的两格被约里克、塔里克先占了（他们站位更固定），扎克去第三常站的格子
    cells = advisor.board_positions(snap, _detail("431000"), snap.comp("431000").units)
    assert _layout(snap, cells) == {
        "安妮": (0, 3),
        "约里克": (1, 0), "塔里克": (1, 1),
        "辛德拉": (2, 0), "扎克": (2, 2),
        "艾希": (3, 0), "璐璐": (3, 1), "吉格斯": (3, 6),
    }


def test_place_units_without_data_uses_range():
    cells = advisor.place_units(["melee", "ranged", "melee2"], {}, {"melee": 1, "ranged": 5, "melee2": 2})
    assert cells == {"melee": 25, "ranged": 1, "melee2": 24}
    # 有数据的先挑，没数据的避开已经占了的格子
    cells = advisor.place_units(["a", "b"], {"a": ((25, 0.9),)}, {"b": 1})
    assert cells == {"a": 25, "b": 24}


def test_team_code_matches_metatft_format(snap):
    comp = snap.comp("431004")
    code = advisor.team_code(snap, comp.units)
    # 网页“复制阵容代码”给的是 0243240843a41942a40041141544a000TFTSet19（同一套英雄，顺序不影响游戏里粘贴）
    assert code.startswith("02") and code.endswith("TFTSet19")
    body = code[2:-len("TFTSet19")]
    assert len(body) == 30
    slots = [body[i:i + 3] for i in range(0, 30, 3)]
    assert sorted(slots) == sorted(["432", "408", "43a", "419", "42a", "400", "411", "415", "44a", "000"])
    assert slots[0] == snap.units[comp.units[0]].code
    assert advisor.team_code(snap, ["DA_Thresh19"]) == "02432" + "000" * 9 + "TFTSet19"
    assert advisor.team_code(snap, ["不存在"]) is None
    # 超过 10 个只取前 10 个
    many = [u for u in snap.units if snap.units[u].code][:12]
    assert len(advisor.team_code(snap, many)) == 2 + 30 + len("TFTSet19")


def test_unlockables_and_by_cost(snap):
    notes = dict(advisor.unlockables(snap, snap.comp("431004").units))
    assert set(notes) == {"DA_Thresh19", "DA_Vladimir19", "DA_Smeech19"}
    assert notes["DA_Vladimir19"].endswith("（8 级起才算）")
    assert advisor.unlock_text(snap, "DA_Jhin19") == ""
    ordered = advisor.by_cost(snap, snap.comp("431004").units)
    costs = [snap.unit_cost(u) for u in ordered]
    assert costs == sorted(costs)


def test_item_priority_uses_detail_when_available(snap):
    from tft_helper.data.snapshot import parse_comp_detail

    comp = snap.comp("431004")
    before = advisor.item_priority(snap, comp)                     # 详情没到：阵容榜里的几件，没有“谁带”
    assert [i.item for i in before][:2] == ["DA_GargoyleStoneplate", "DA_InfinityEdge"]
    assert not any(i.holders for i in before)
    d = parse_comp_detail(load("comp_details_431004"), "431004")
    after = advisor.item_priority(snap, comp, d, top=8)
    assert len(after) == 8 and after[0].holders[0].unit == "DA_Thresh19"
    assert [i.count for i in after] == sorted((i.count for i in after), reverse=True)
    assert all(snap.items[i.item].kind in ("craftable", "emblem") for i in after)


def test_item_carriers_and_their_items(snap):
    from tft_helper.data.snapshot import parse_comp_detail

    d = parse_comp_detail(load("comp_details_431004"), "431004")
    carriers = advisor.item_carriers(d)
    assert all(c.priority >= 0.1 for c in carriers)
    assert [c.unit for c in carriers][:2] == ["DA_Thresh19", "DA_Jhin19"]
    assert "DA_KSante19" not in [c.unit for c in carriers]          # 前排挂件很少带满 3 件
    items = advisor.carrier_items(snap, d, "DA_Jhin19")
    assert items[0][0] == "DA_InfinityEdge" and 0.8 < items[0][1] <= 1
    assert all(snap.items[i].kind in ("craftable", "emblem") for i, _ in items)
    assert [r for _, r in items] == sorted((r for _, r in items), reverse=True)
