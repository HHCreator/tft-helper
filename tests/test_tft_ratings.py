"""装备评级和适配英雄：档位要和 MetaTFT 网页一样（期望值是 2026-12-24 在网页上看到的）。"""

from __future__ import annotations

import math

import pytest

from tft_fake import HYDRA, load, raw_data, snap  # noqa: F401  （snap 是 fixture）
from tft_helper.data.models import ItemFit
from tft_helper.data.ratings import best_fits, item_fits, rate_items
from tft_helper.data.snapshot import build_snapshot, restat


@pytest.mark.parametrize("name, tier", [
    ("石像鬼石板甲", "S"), ("窃贼手套", "A"), ("正义之手", "B"), ("水银", "C"),
    ("巨型九头蛇", "S"), ("智慧末刃", "A"), ("大亨之铠", "B"), ("卢登的激荡", "D"),
    ("光明版正义之手", "S"), ("光明版饮血剑", "B"), ("光明版水银", "C"),
    ("舞者纹章", "S"), ("法师纹章", "B"),
])
def test_item_tiers_match_the_site(snap, name, tier):
    item = next(i for i in snap.items.values() if i.name == name)
    assert snap.item_ratings[item.id].tier == tier


def test_ratings_are_sorted_and_only_cover_items_you_choose_between(snap):
    ratings = list(snap.item_ratings.values())
    assert [r.score for r in ratings] == sorted((r.score for r in ratings), reverse=True)
    assert {snap.items[r.item].kind for r in ratings} == {"craftable", "artifact", "radiant", "emblem"}
    plate = snap.item_ratings["DA_GargoyleStoneplate"]
    assert plate.count == sum(load("items_matches")["results"][0]["places"])
    assert plate.rate == pytest.approx(plate.count / 8130140) and 4 < plate.avg < 4.5


def test_craftables_are_discounted_when_few_people_use_them(snap):
    # 金铲铲冠冕平均名次很好，但几乎没人出：网页给 C，不是 S
    crown = snap.item_ratings["DA_TacticiansCrown"]
    assert crown.avg < 4.2 and crown.rate < 0.03 and crown.tier == "C"


def test_missing_or_empty_stats_give_no_ratings(snap):
    assert rate_items(None, snap.items) == {}
    assert rate_items({"results": load("items_matches")["results"], "games": []}, snap.items) == {}
    raw = raw_data()
    del raw["items_matches"], raw["lookup_en"]      # 可选数据没下载到
    bare = build_snapshot(raw)
    assert bare.item_ratings == {} and bare.en_names == {}


def test_champion_tiers_match_the_site(snap):
    fits = item_fits(load(f"item_detail_{HYDRA}"))
    assert [(snap.name(f.unit), f.tier) for f in fits if f.unit in snap.units][:4] == [
        ("卡莎", "S"), ("艾希", "S"), ("格雷福斯", "S"), ("薇恩", "A")]
    assert fits[4].unit == "DA_Briar19" and fits[4].tier == "B"
    kaisa = fits[0]
    assert kaisa.change < -1 and kaisa.count == 16527 and 0.3 < kaisa.share < 0.35


def test_champion_that_always_wears_it_still_gets_a_number():
    # 每一盘都带着：没有“不带”的对局可比，不能除以零
    fits = item_fits({"units": [{"unit": "A", "places": [50, 40, 30, 20, 10, 5, 3, 2]}],
                      "units_overall": [{"unit": "A", "places": [50, 40, 30, 20, 10, 5, 3, 2]}]})
    assert len(fits) == 1 and math.isfinite(fits[0].score) and fits[0].share == 1.0


def test_champions_without_games_are_skipped():
    assert item_fits(None) == () and item_fits({"units": [], "units_overall": []}) == ()
    fits = item_fits({"units": [{"unit": "A", "places": [0] * 8}, {"unit": "没有总数", "places": [9] * 8},
                                {"unit": "B", "places": [9, 0, 0, 0, 0, 0, 0, 0]}],
                      "units_overall": [{"unit": "A", "places": [9] * 8}, {"unit": "B", "places": [90] * 8}]})
    assert [f.unit for f in fits] == ["B"]


def test_best_fits_leave_out_the_worst_tier():
    fits = [ItemFit(str(i), tier, 0, 0, 0, 0) for i, tier in enumerate("SABCD")]
    assert [f.tier for f in best_fits(fits, 3)] == ["S", "A", "B"]
    assert [f.tier for f in best_fits(fits, 9)] == ["S", "A", "B", "C"]


def test_changing_ranks_keeps_the_old_ratings_when_the_new_ones_did_not_arrive(snap):
    raw = raw_data()
    args = (snap, raw["comps_data"], raw["comps_stats"], raw["comp_augment_tiers"], "CHALLENGER")
    assert restat(*args).item_ratings == snap.item_ratings
    items = raw["items_matches"]
    for row in items["results"]:
        row["places"] = [0] * 7 + [100]
    assert {r.tier for r in restat(*args, items).item_ratings.values()} == {"D"}
