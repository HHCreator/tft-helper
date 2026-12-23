"""录像识别：装备栏的变化 → 每回合手里有哪些成装、散件。装备栏的内容都是编的。"""

from __future__ import annotations

import pytest

from vod_fake import item, units, zh  # noqa: F401 — fixture
from tft_helper.vod.game import Game, Round, ShopEvent, item_events
from tft_helper.vod.reader import Reading
from tft_helper.vod.stock import stocks

STAGES = ("2-5", "2-6", "2-7", "3-1", "3-2", "3-3", "3-4", "3-5")       # 每回合 40 秒，从 2-5 开始


@pytest.fixture()
def held(zh):
    """给一串 (时间, 装备栏)，返回 {回合: (成装, 散件, 这回合新得到的)}，名字都去掉 DA_ 前缀。"""

    def run(*bars: tuple[float, str], final: str = "") -> dict[str, tuple[str, str, str]]:
        events = item_events([Reading(t, "items", _ids(names)) for t, names in bars], zh, 40.0 * len(STAGES))
        rounds = [Round(s, 40.0 * k, 40.0 * k + 40, items=[e for e in events if 40 * k <= e.t < 40 * k + 40])
                  for k, s in enumerate(STAGES)]
        found = stocks(Game(rounds, final_items=tuple(_ids(final))), zh)
        return {r.stage: (_plain(s.built), _plain(s.parts), _plain(s.coming)) for r, s in zip(rounds, found)}

    return run


def _ids(names: str) -> list[str]:
    return [i if i.startswith("DA_") else item(i) for i in names.split()]


def _plain(ids) -> str:
    return " ".join(i.replace("DA_Component_", "").replace("DA_", "") for i in ids)


def test_two_parts_worn_one_after_another_are_not_one_item(held):
    """大剑、拳套先后带上，可能在两个英雄身上：没有证据就还是散件。"""
    found = held((1, "BFSword SparringGloves"), (10, "SparringGloves"), (30, ""))
    assert found["2-5"] == ("", "", "BFSword SparringGloves") and found["3-5"] == ("", "BFSword SparringGloves", "")


def test_parts_that_leave_together_became_an_item(held):
    assert held((1, "BFSword SparringGloves"), (10, ""))["2-6"] == ("InfinityEdge", "", "")            # 一起带到一个英雄身上
    assert held((1, "BFSword SparringGloves"), (10, "InfinityEdge"))["2-6"] == ("InfinityEdge", "", "")   # 在装备栏里合


def test_an_item_that_comes_back_was_made_when_its_second_part_went_on(held):
    """3-1 卖了英雄，无尽回到装备栏：从 2-6 带上拳套那时起就是成装了。"""
    found = held((1, "BFSword SparringGloves"), (10, "SparringGloves"), (50, ""), (130, "InfinityEdge"))
    assert found["2-6"] == ("", "BFSword SparringGloves", "") and found["2-7"] == found["3-1"] == ("InfinityEdge", "", "")
    assert found["3-2"] == ("InfinityEdge", "", "")                      # 不算又得到一件


def test_what_the_last_page_shows_settles_the_rest(held):
    """一直带到最后的没有机会回到装备栏：按结算页上的算。结算页上没有的还是散件。"""
    bars = (1, "BFSword SparringGloves ChainVest"), (10, "SparringGloves ChainVest"), (50, "ChainVest"), (90, "")
    assert held(*bars, final="InfinityEdge")["2-7"] == ("InfinityEdge", "ChainVest", "")
    assert held(*bars, final="SteadfastHeart")["3-1"] == ("SteadfastHeart", "BFSword", "")
    assert held(*bars, final="InfinityEdge EdgeOfNight")["3-1"][0] == "InfinityEdge"      # 只有一把大剑，合不出两件


def test_parts_that_come_back_with_an_item_are_not_new(held):
    """卖英雄时成装和散件一起回来。3-1 是野怪掉的可以捡的时候，单独多出来的散件才算新的。"""
    bars = (1, "BFSword SparringGloves ChainVest"), (10, "ChainVest"), (20, "")
    sold = held(*bars, (125, "InfinityEdge ChainVest"))
    assert sold["3-1"] == ("InfinityEdge", "ChainVest", "") and sold["3-2"][:2] == ("InfinityEdge", "ChainVest")
    fresh = held(*bars, (125, "ChainVest"))
    assert fresh["3-1"][2] == "ChainVest" and fresh["3-2"][1] == "ChainVest ChainVest"
    assert held(*bars, (165, "ChainVest"))["3-2"] == ("InfinityEdge", "ChainVest", "")     # 平常的回合不掉装备：是拿下来的


def test_the_reforger_changes_one_item_into_another(held):
    """重铸以后冒出来的成装，换掉的是英雄身上的那件；没见过那件合起来，就是两个没下落的散件。"""
    reforge = (52, "DA_Reforger"), (55, ""), (56, "GuinsoosRageblade")
    known = held((1, "BFSword SparringGloves"), (10, ""), *reforge)
    assert known["2-6"][0] == "InfinityEdge" and known["2-7"] == ("GuinsoosRageblade", "", "")
    unknown = held((1, "BFSword SparringGloves ChainVest"), (10, "SparringGloves ChainVest"), (20, "ChainVest"), *(
        (t, f"ChainVest {names}") for t, names in reforge))
    assert unknown["2-6"][:2] == ("", "BFSword ChainVest SparringGloves") and unknown["2-7"][:2] == ("GuinsoosRageblade", "ChainVest")


def test_the_reforger_can_change_a_component_first(held):
    """装备栏里的锁子甲重铸成反曲（只闪了一下，没认出来），再和早就带着的拳套合成轻语。"""
    found = held((1, "SparringGloves ChainVest DA_Reforger"), (10, "ChainVest DA_Reforger"), (50, "DA_Reforger"), (51, ""), (130, "LastWhisper"))
    assert found["2-6"][:2] == ("", "ChainVest SparringGloves") and found["2-7"] == found["3-1"] == ("LastWhisper", "", "")


def test_the_remover_gives_back_what_was_worn(held):
    found = held((1, "BFSword DA_ItemRemover"), (10, "DA_ItemRemover"), (124, ""), (126, "BFSword"))
    assert found["3-1"][2] == "" and found["3-2"] == ("", "BFSword", "")


def test_a_component_from_the_carousel_is_new_once(held):
    """选秀回合多出来的那件是新的；同一阶段后面再多出来的，是从英雄身上拿回来的。"""
    bars = (1, "BFSword"), (10, "")
    found = held(*bars, (270, "BFSword"), (275, ""), (285, "BFSword"))
    assert found["3-4"][2] == "BFSword" and found["3-5"][1:] == ("BFSword BFSword", "")


def test_cards_not_used_for_a_while_were_sold(zh):
    """2-5 买的三张奥拉夫以后再没上过场，过两回合就不算在手里了；内瑟斯 3-3 又上场，一直算。"""
    def buys(t: float, names: str) -> list[ShopEvent]:
        return [ShopEvent(t, "buy", u) for u in units(names)]

    rounds = [Round(s, 40.0 * k, 40.0 * k + 40) for k, s in enumerate(STAGES)]
    rounds[0].bought = buys(5, "Olaf Olaf Olaf Nasus Nasus")
    rounds[0].fought = dict.fromkeys(units("Olaf Nasus"), 1)
    rounds[5].fought = {units("Nasus")[0]: 1}
    olaf, nasus = units("Olaf Nasus")
    found = [(s.copies.get(olaf, 0), s.copies.get(nasus, 0)) for s in stocks(Game(rounds), zh)]
    assert found == [(0, 0), (3, 2), (3, 2), (0, 2), (0, 2), (0, 2), (0, 2), (0, 2)]
