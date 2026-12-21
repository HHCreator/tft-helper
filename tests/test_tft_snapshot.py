"""MetaTFT 原始数据 → Snapshot：阵容统计、名字、羁绊档位、出装、海克斯、详情。"""

from __future__ import annotations

import pytest

from tft_fake import load, raw_data, snap  # noqa: F401  （snap 是 fixture）
from tft_helper.data import ranks
from tft_helper.data.models import comp_tier, pretty_id
from tft_helper.data.snapshot import build_snapshot, parse_comp_detail, restat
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
    assert all(b.early and b.win is not None for b in d.early_boards)
    assert d.early_boards[0].count >= d.early_boards[1].count          # 每个等级最常见的在前
    assert d.early_boards[0].win == pytest.approx(0.4538)               # 回合胜率（网页 Lvl 4 写 45.3%）
    assert d.builds[0].unit == "DA_Thresh19" and d.builds[0].count == 48489
    assert all(len(b.items) == 3 for b in d.builds)
    assert d.three_star_rates["DA_Jhin19"] == pytest.approx(0.01, abs=0.005)
    assert d.usual_star("DA_Thresh19") == 2


def test_comp_detail_items_carriers_and_build_shares(snap):
    raw = load("comp_details_431004")
    d = parse_comp_detail(raw, "431004")
    # 装备：出场多的在前；rate = 平均每局几件（MetaTFT 的 pcnt），“谁带”留着 item_pick / unit_pick
    gargoyle = d.items[0]
    assert gargoyle.item == "DA_GargoyleStoneplate" and gargoyle.rate == pytest.approx(1.077, abs=0.001)
    assert [i.count for i in d.items] == sorted((i.count for i in d.items), reverse=True)
    holder = gargoyle.holders[0]
    assert holder.unit == "DA_Thresh19" and holder.share == pytest.approx(0.887, abs=0.001)
    assert holder.unit_rate == pytest.approx(0.958, abs=0.001)
    assert d.items_on("DA_Thresh19")[0] == ("DA_GargoyleStoneplate", holder.unit_rate)
    # 带装备的英雄：按整个阵容里带满 3 件的比例排
    carriers = [c.unit for c in d.carriers]
    assert carriers[:5] == ["DA_Thresh19", "DA_Jhin19", "DA_Vladimir19", "DA_Mel19", "DA_Smeech19"]
    thresh = d.carrier("DA_Thresh19")
    assert thresh.full_rate == pytest.approx(0.949, abs=0.001)
    assert thresh.priority == pytest.approx(thresh.rate * thresh.full_rate)
    assert 2.8 < thresh.avg_items < 3.0
    smeech = d.carrier("DA_Smeech19")
    assert smeech.rate < 0.5 and smeech.priority < smeech.full_rate      # 只有一半的对局有史密奇
    # 整套出装：带满 3 件最多的 5 个英雄，每人按盘数取前三；出场率 = 盘数 / 这个英雄带满 3 件的盘数
    assert [b.unit for b in d.builds][::3] == carriers[:5]
    for unit in carriers[:5]:
        rows = d.builds_for(unit)
        assert 1 <= len(rows) <= 3 and [b.count for b in rows] == sorted((b.count for b in rows), reverse=True)
        for b in rows:
            assert b.share == pytest.approx(b.count / d.carrier(unit).full_count, rel=1e-6)
    assert d.builds_for("DA_Thresh19")[0].share == pytest.approx(0.2857, abs=0.001)


def test_comp_top_items_have_rates(snap):
    top = snap.comp("431004").top_items
    assert top[0].item == "DA_GargoyleStoneplate" and top[0].rate > 1 and not top[0].holders


def test_comp_detail_boards_top3_by_score_and_merged():
    raw = load("comp_details_431004")
    d = parse_comp_detail(raw, "431004")
    assert {b.level for b in d.boards} == {7, 8, 9, 10, 11}
    for level in (7, 8, 9, 10, 11):
        boards = [b for b in d.boards if b.level == level]
        assert 1 <= len(boards) <= 3
        assert [b.avg for b in boards] == sorted(b.avg for b in boards)            # 和网页一样按平均名次排
        assert len({frozenset(b.units) for b in boards}) == len(boards)          # 英雄一样的合成一套
        top3 = sorted(raw["results"]["options"][str(level)], key=lambda r: -r["score"])[:3]
        assert sum(b.count for b in boards) == sum(r["count"] for r in top3)
    # 9 级前三套英雄完全一样（只差纹章），合成一套，名次按盘数加权
    nine = [b for b in d.boards if b.level == 9]
    rows = raw["results"]["options"]["9"]
    assert len(nine) == 1
    assert nine[0].avg == pytest.approx(sum(r["avg"] * r["count"] for r in rows) / sum(r["count"] for r in rows))
    assert not nine[0].early and nine[0].win is None
    assert [b.level for b in d.boards_at(7)] == [7, 7, 7, 7, 7]   # 前期过渡两套 + 停在 7 级的三套
    assert d.boards_at(7)[0].early


def test_comp_detail_rolls_and_positions():
    d = parse_comp_detail(load("comp_details_431004"), "431004")
    # 网页 Levelling：Lvl 8 ↻19.3、Lvl 9 ↻13.4、Lvl 10 ↻8.8
    assert round(d.rolls_at(8), 1) == 19.3 and round(d.rolls_at(9), 1) == 13.4 and round(d.rolls_at(10), 1) == 8.8
    assert d.rolls_at(1) == 0.0                 # 原始数据是负数，按 0 算
    assert d.roll_level() == 8
    assert d.positions["DA_Thresh19"][0][0] == 25
    assert d.positions["DA_Thresh19"][0][1] == pytest.approx(0.61, abs=0.01)
    assert sum(share for _cell, share in d.positions["DA_Jhin19"]) == pytest.approx(1.0)

    reroll = parse_comp_detail(load("comp_details_431000"), "431000")
    assert reroll.roll_level() == 6 and round(reroll.rolls_at(6), 1) == 57.1
    assert reroll.levels(200)[0] == 4


def test_units_have_planner_code_unlock_and_range(snap):
    thresh = snap.units["DA_Thresh19"]
    assert thresh.code == "432" and thresh.range == 1
    assert thresh.unlockable and "古典乐" in thresh.unlock and thresh.unlock_level == 0
    vlad = snap.units["DA_Vladimir19"]
    assert vlad.unlock_level == 8 and "前两排" in vlad.unlock
    jhin = snap.units["DA_Jhin19"]
    assert not jhin.unlockable and jhin.unlock == "" and jhin.range >= 4
    assert snap.short_name("DA_RenataGlasc19") == "烈娜塔"


def test_restat_with_other_ranks(snap):
    raw = raw_data()
    stats = raw["comps_stats"]
    # 让 431000 在新段位里名次差很多
    for row in stats["results"]:
        if row["cluster"] == "431000":
            n = row["places"][8]
            row["places"] = [0, 0, 0, 0, 0, 0, 0, n, n]
    stats["filter_adjustment"] = {"override_applied": True, "original_rank_filter": "CHALLENGER",
                                  "new_rank_filter": "CHALLENGER,GRANDMASTER"}
    new = restat(snap, raw["comps_data"], stats, raw["comp_augment_tiers"], "CHALLENGER")
    assert new.ranks == "CHALLENGER" and new.ranks_used == "CHALLENGER,GRANDMASTER"
    ashe = new.comp("431000")
    assert ashe.avg == pytest.approx(8.0) and ashe.tier == "D"
    assert new.comps[-1].id == "431000"
    assert new.units is snap.units and new.items is snap.items      # 其余数据照旧
    assert snap.comp("431000").tier == "S"                          # 原来的不动
    assert snap.ranks == ranks.DEFAULT_RANKS and snap.ranks_used == ""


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
