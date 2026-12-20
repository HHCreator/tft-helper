"""MetaTFT 原始数据 → Snapshot：阵容统计、名字、羁绊档位、出装、海克斯、详情。"""

from __future__ import annotations

import pytest

from tft_fake import load, raw_data, snap  # noqa: F401  （snap 是 fixture）
from tft_helper.data.models import comp_tier, pretty_id
from tft_helper.data.snapshot import build_snapshot, parse_comp_detail
from tft_helper.data.text import plain_text


def test_basic_info(snap):
    assert (snap.tft_set, snap.set_name, snap.patch, snap.cluster_id) == ("TFTSet19", "Set 19", "19.2b", 431)
    assert snap.total_boards == 4249640
    assert snap.warnings == []


def test_comps_sorted_and_stats_from_place_distribution(snap):
    assert [c.id for c in snap.comps] == ["431004", "431000", "431010", "431022", "431057"]
    thresh = snap.comp("431004")
    places = next(r["places"] for r in load("comps_stats")["results"] if r["cluster"] == "431004")
    n = places[8]
    assert thresh.count == n
    assert thresh.avg == pytest.approx(sum((i + 1) * places[i] for i in range(8)) / n)
    assert thresh.top4 == pytest.approx(sum(places[:4]) / n)
    assert thresh.win == pytest.approx(places[0] / n)
    assert thresh.share == pytest.approx(n / 4249640)
    assert thresh.tier == "S"
    assert snap.comp("431057").tier == "D"


def test_comp_names_units_and_traits_are_localized(snap):
    thresh = snap.comp("431004")
    assert thresh.name == "古典乐 锤石"
    assert thresh.levelling == "Fast 8"
    # 有推荐出装的英雄（主 C、主坦）排前面，其余按费用从高到低
    assert thresh.units[:4] == ("DA_Thresh19", "DA_Jhin19", "DA_Vladimir19", "DA_Mel19")
    assert thresh.carries == ("DA_Thresh19", "DA_Jhin19", "DA_Vladimir19", "DA_Mel19")
    costs = [snap.unit_cost(u) for u in thresh.units[4:]]
    assert costs == sorted(costs, reverse=True)
    # 羁绊：第几档、这一档要几个人（按 lookup 的 minUnits）
    virtuosos = thresh.traits[0]
    assert (virtuosos.id, virtuosos.level, virtuosos.needed) == ("DA_Virtuosos19", 2, 4)
    assert snap.name("DA_Virtuosos19") == "古典乐"


def test_three_stars_only_lists_units_on_the_final_board(snap):
    ashe = snap.comp("431000")
    assert ashe.three_stars[:3] == ("DA_Ashe19", "DA_Annie19", "DA_Lulu19")
    assert all(u in ashe.units for u in ashe.three_stars)
    assert snap.comp("431004").three_stars == ()     # 速 8 阵容不追三星


def test_builds_items_and_augments(snap):
    thresh = snap.comp("431004")
    jhin = thresh.best_build("DA_Jhin19")
    assert [snap.name(i) for i in jhin.items] == ["无尽之刃", "最后的轻语", "舞者纹章"]
    assert jhin.place_change < 0
    assert [(a.id, a.tier) for a in thresh.augments] == [
        ("DA_Expedition", "S"), ("DA_RadiantRelic", "S"), ("DA_HeartOfSteel", "S"),
    ]
    wanted = thresh.wanted_items()
    assert wanted[:3] == ["DA_GargoyleStoneplate", "DA_SpiritVisage", "DA_InfinityEdge"]
    assert len(wanted) == len(set(wanted))


def test_visible_comps_hide_rare_ones(snap):
    assert [c.id for c in snap.visible_comps()] == ["431004", "431000", "431010", "431022"]
    assert len(snap.visible_comps(min_share=0)) == 5


def test_items_kinds_and_components(snap):
    ie = snap.items["DA_InfinityEdge"]
    assert ie.kind == "craftable"
    assert ie.composition == ("DA_Component_BFSword", "DA_Component_SparringGloves")
    assert snap.items["DA_Mosher19_Emblem"].kind == "emblem"
    assert snap.items["DA_HandOfJusticeRadiant"].kind == "radiant"
    assert snap.items["DA_Artifact_GoldCollector"].kind == "artifact"
    assert [i.name for i in snap.components()][:3] == ["暴风大剑", "反曲之弓", "无用大棒"]
    assert len(snap.components()) == 10


def test_augment_tier_list_and_rarity(snap):
    assert list(snap.augment_tiers) == ["S", "A", "B", "C", "D"]
    shimmer = snap.augments["DA_AllThatShimmers"]
    assert (shimmer.name, shimmer.rarity_label, shimmer.tier) == ("闪若金鳞", "金", "S")
    assert snap.augments["DA_Expedition"].tier == "B"


def test_unit_and_item_stats(snap):
    assert snap.unit_stats["DA_Thresh19"].items[0] == "DA_GargoyleStoneplate"
    assert "DA_Jhin19" in snap.item_stats["DA_InfinityEdge"].units


def test_missing_stats_fall_back_to_comps_data_overall():
    raw = raw_data()
    raw["comps_stats"]["results"] = [r for r in raw["comps_stats"]["results"] if r["cluster"] != "431000"]
    snap = build_snapshot(raw)
    ashe = snap.comp("431000")
    overall = raw["comps_data"]["results"]["data"]["cluster_details"]["431000"]["overall"]
    assert ashe.avg == overall["avg"] and ashe.count == overall["count"]
    assert ashe.top4 is None and ashe.win is None


def test_comp_detail():
    d = parse_comp_detail(load("comp_details_431004"), "431004")
    assert d.level_timings == ((5, "2-5"), (6, "3-2"), (7, "3-6"), (8, "4-2"), (9, "5-5"), (10, "7-1"))
    assert d.final_levels[0][0] == 9 and d.final_levels[0][1] == pytest.approx(0.52, abs=0.01)
    assert [b.level for b in d.early_boards] == [4, 4, 5, 5, 6, 6, 7, 7]
    assert d.early_boards[0].count >= d.early_boards[1].count          # 每个等级最常见的在前
    assert [b.level for b in d.boards] == [7, 8, 9, 10, 11]
    assert d.builds[0].unit == "DA_Thresh19" and d.builds[0].count == 48489
    assert all(len(b.items) == 3 for b in d.builds)
    assert d.three_star_rates["DA_Jhin19"] == pytest.approx(0.01, abs=0.005)


@pytest.mark.parametrize("avg, tier", [(4.17, "S"), (4.25, "A"), (4.49, "A"), (4.6, "B"), (4.8, "C"), (5.0, "D"), (6.2, "D")])
def test_comp_tier_bounds(avg, tier):
    assert comp_tier(avg) == tier


def test_pretty_id():
    assert pretty_id("DA_Thresh19") == "Thresh"
    assert pretty_id("DA_Component_BFSword") == "BFSword"


def test_plain_text_resolves_curve_values():
    desc = '在战斗开始<TFTCurveTable row="Delay"/>秒后，晕眩<TFTCurveTable row="Pct" format="p"/>。<Rules>澳门</>\r\n<img id="x"/>攻速<TFTCurveTable row="AS" format="PercentMinusOne"/>'
    curves = {"Delay": [[1, 8]], "Pct": [[1, 0.25]], "AS": [[1, 1.08]]}
    assert plain_text(desc, curves) == "在战斗开始8秒后，晕眩25%。澳门\n攻速8%"
    assert plain_text('<TFTCurveTable row="Missing"/>伤害', {}) == "?伤害"
    assert plain_text(None) == ""
