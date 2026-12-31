"""录像识别：装备栏的变化 → 每回合手里有哪些成装、散件；买牌、卖牌 → 手里各几张。内容都是编的。"""

from __future__ import annotations

import pytest

from vod_fake import item, units, zh  # noqa: F401 — fixture
from tft_helper.vod.board import BoardGuess
from tft_helper.vod.game import Game, ItemEvent, Round, Sale, ShopEvent, item_events
from tft_helper.vod.reader import Reading
from tft_helper.vod.stock import hands, sale_value, stocks

STAGES = ("2-5", "2-6", "2-7", "3-1", "3-2", "3-3", "3-4", "3-5")       # 每回合 40 秒，从 2-5 开始


@pytest.fixture()
def held(zh):
    """给一串 (时间, 装备栏)，返回 {回合: (成装, 散件, 这回合新得到的)}，名字都去掉 DA_ 前缀。sold：什么时候卖过英雄。"""

    def run(*bars: tuple[float, str], final: str = "", sold: tuple[float, ...] = ()) -> dict[str, tuple[str, str, str]]:
        events = item_events([Reading(t, "items", _ids(names)) for t, names in bars], zh, 40.0 * len(STAGES))
        rounds = [Round(s, 40.0 * k, 40.0 * k + 40, items=[e for e in events if 40 * k <= e.t < 40 * k + 40],
                        sales=[Sale(t, 1) for t in sold if 40 * k <= t < 40 * k + 40]) for k, s in enumerate(STAGES)]
        found = stocks(Game(rounds, final_items=tuple(_ids(final))), zh)
        return {r.stage: (_plain(s.built), _plain(s.parts), _plain(s.coming)) for r, s in zip(rounds, found)}

    return run


def _ids(names: str) -> list[str]:
    """问号是没认出来的格子。"""
    return ["" if i == "?" else i if i.startswith("DA_") else item(i) for i in names.split()]


def _plain(ids) -> str:
    return " ".join(i.replace("DA_Component_", "").replace("DA_", "") for i in ids)


def test_two_parts_worn_one_after_another_are_not_one_item(held):
    """大剑、拳套先后带上，可能在两个英雄身上：没有证据就还是散件。"""
    found = held((3, "BFSword SparringGloves"), (10, "SparringGloves"), (30, ""))
    assert found["2-5"] == ("", "", "BFSword SparringGloves") and found["3-5"] == ("", "BFSword SparringGloves", "")


def test_the_carousel_item_counts_from_the_start_of_the_round(held):
    """选秀拿的那件，回合刚换那一下才到装备栏：早一点晚一点看到，都算这回合开始时就有。"""
    assert [held((t, "BFSword"))["3-1"][1] for t in (119.8, 120.9, 123)] == ["BFSword", "BFSword", ""]


def test_parts_that_leave_together_became_an_item(held):
    assert held((1, "BFSword SparringGloves"), (10, ""))["2-6"] == ("InfinityEdge", "", "")            # 一起带到一个英雄身上
    assert held((1, "BFSword SparringGloves"), (10, "InfinityEdge"))["2-6"] == ("InfinityEdge", "", "")   # 在装备栏里合
    # 选海克斯、选秀的时候看不到装备栏，回来一下子少了好几件：少了两个散件，就是合成了一件
    assert held((1, "BFSword SparringGloves Deathblade"), (10, ""))["2-6"] == ("Deathblade InfinityEdge", "", "")
    assert held((1, "BFSword SparringGloves"), (10, "ChainVest"))["2-6"] == ("InfinityEdge", "ChainVest", "")


def test_an_item_made_on_the_bench_is_seen_before_its_parts_are_gone(held):
    """在装备栏里合：成装先看清楚，两个散件过几秒才没，可能还不是一起没的。只合了一件，也不剩散件。"""
    want = ("InfinityEdge", "", "")
    assert held((1, "BFSword SparringGloves"), (10, "BFSword SparringGloves InfinityEdge"), (13, "InfinityEdge"))["2-6"] == want
    assert held((1, "BFSword SparringGloves"), (10, "BFSword SparringGloves InfinityEdge"), (12, "BFSword InfinityEdge"), (15, "InfinityEdge"))["2-6"] == want
    assert held((1, "BFSword SparringGloves"), (10, "BFSword"), (11, "BFSword InfinityEdge"), (14, "InfinityEdge"))["2-6"] == want
    # 过了很久才用掉的，是另一回事
    late = held((1, "BFSword SparringGloves"), (10, "BFSword SparringGloves InfinityEdge"), (30, "InfinityEdge"))
    assert late["2-6"][0] == "InfinityEdge InfinityEdge"


def test_parts_worn_right_after_each_other_are_one_item(held):
    """两秒里先后带上的大剑、拳套：带到同一个英雄身上，合成了。身上没有配得上的就还是散件。"""
    found = held((1, "BFSword SparringGloves ChainVest"), (10, "SparringGloves ChainVest"), (12, "ChainVest"), (13, ""))
    assert found["2-6"] == ("InfinityEdge", "ChainVest", "")


def test_parts_are_paired_in_the_order_they_left(held):
    """有一格看不清，四个散件像是一起没的：照先后，挨着的两个合成一件，不是先凑平时合得多的。"""
    bars = [(1, "BFSword SparringGloves TearOfTheGoddess NegatronCloak"), (10, "? SparringGloves TearOfTheGoddess NegatronCloak"),
            (11, "? TearOfTheGoddess NegatronCloak"), (13, "? NegatronCloak"), (14, "?"), (15, "")]
    assert held(*bars)["2-6"] == ("AdaptiveHelm InfinityEdge", "", "")
    bars[1:3] = [(10, "BFSword SparringGloves ? NegatronCloak"), (11, "BFSword ? NegatronCloak")]
    assert held(*bars)["2-6"][0] == held(*bars[:3], (13, "BFSword ?"), (14, "?"), (15, ""))["2-6"][0] != "AdaptiveHelm InfinityEdge"


def test_parts_that_leave_at_one_glance_go_together_first(zh):
    """弓和斗篷同一眼没的（有格子刚被挡住，不敢说一定是一起的）：先互相配，不拿斗篷去配前两秒带上去的大剑。"""
    sword, cloak, bow = _ids("BFSword NegatronCloak RecurveBow")
    events = [ItemEvent(1, "gain", i) for i in (sword, cloak, bow)] + [ItemEvent(10, "use", sword), *(ItemEvent(12, "use", i, dim=True) for i in (cloak, bow))]
    after = stocks(Game([Round("2-1", 0, 40, items=events), Round("2-2", 40, 80)]), zh)[1]
    assert (_plain(after.built), _plain(after.parts)) == ("KrakensFury", "BFSword")


def test_items_that_come_back_together_were_not_made_on_the_bench(held):
    """卖了英雄，轻语、朔极一起回到装备栏，紧接着又合了鬼索、无尽：轻语不是拿这时的弓和拳套现合的。"""
    old = (1, "RecurveBow SparringGloves"), (5, ""), (15, "SparringGloves GiantsBelt"), (20, "")
    parts = "BFSword NeedlesslyLargeRod RecurveBow SparringGloves"
    found = held(*old, (45, parts), (60, f"{parts} LastWhisper StrikersFlail"), (63, "BFSword SparringGloves LastWhisper StrikersFlail"), (65, "LastWhisper StrikersFlail"))
    assert found["2-6"][0] == "LastWhisper StrikersFlail"
    assert found["2-7"][:2] == ("GuinsoosRageblade InfinityEdge LastWhisper StrikersFlail", "")


def test_an_item_already_on_the_bench_takes_its_own_parts(held):
    """链枷先在装备栏里露了面，散件过一秒才没：先扣掉它的两个散件，剩下的才是另一件。"""
    parts = "SparringGloves GiantsBelt RecurveBow BFSword"
    found = held((1, parts), (10, f"{parts} StrikersFlail"), (11, "StrikersFlail"))
    assert found["2-6"] == ("GiantSlayer StrikersFlail", "", "")


def test_items_that_turn_into_others_are_not_gained_or_used(zh):
    """潘朵拉的装备：大剑变成锁子甲，手里还是一个散件，锁子甲也不算新得到的。"""
    sword, vest = _ids("BFSword ChainVest")
    rounds = [Round("2-1", 0, 40, items=[ItemEvent(5, "gain", sword)]), Round("2-2", 40, 80, items=[ItemEvent(41, "turn", vest, (sword,))]), Round("2-3", 80, 120)]
    found = stocks(Game(rounds), zh)
    assert [s.parts for s in found] == [(), (vest,), (vest,)] and [s.coming for s in found] == [(sword,), (), ()]


def test_a_wrong_guess_is_taken_back(held):
    """猜是合成了，后来看出来不是：卖了英雄，散件自己回到装备栏；回来的是用着那件散件的别的成装；结算页上没有。"""
    bars = (1, "BFSword SparringGloves"), (10, "SparringGloves"), (12, "")
    assert held(*bars)["3-3"][:2] == ("InfinityEdge", "")
    assert held(*bars, (170, "BFSword"), sold=(169,))["3-3"][:2] == ("", "BFSword SparringGloves")             # 3-2 卖了带大剑的，拳套还带着
    assert held(*bars, (170, "BFSword"), sold=(150,))["3-3"] == ("InfinityEdge", "BFSword", "")                 # 没卖谁：又得到一把大剑，无尽还在
    assert held(*bars, (45, "ChainVest"), (90, ""), (170, "EdgeOfNight"))["3-3"][:2] == ("EdgeOfNight", "SparringGloves")
    assert held(*bars, final="EdgeOfNight")["3-3"][:2] == ("", "BFSword SparringGloves")
    assert held(*bars, final="InfinityEdge")["3-3"][:2] == ("InfinityEdge", "")


def test_a_guess_taken_back_too_soon_is_put_together_again(held):
    """新得到一把大剑，两秒里正好卖了个英雄，无尽就被拆开了；几秒后无尽自己回到装备栏：拆错了，大剑是新的，拳套也没有剩下来。"""
    bars = (1, "BFSword SparringGloves"), (10, "SparringGloves"), (12, ""), (165, "BFSword")
    found = held(*bars, (170, "BFSword InfinityEdge"), sold=(166,))
    assert found["3-1"] == ("InfinityEdge", "", "") and found["3-3"][:2] == ("InfinityEdge", "BFSword") and found["3-2"][2] == "BFSword"
    late = held(*bars, (180, "BFSword InfinityEdge"), sold=(166,))                                              # 隔久了才来的，是又合了一件
    assert late["3-3"][0] == "InfinityEdge" and late["3-3"][1] != "BFSword"
    worn = held(*bars, (168, ""), (170, "InfinityEdge"), sold=(166,))                                           # 新的大剑已经带上了
    assert worn["3-3"][:2] == ("InfinityEdge", "BFSword")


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
    # 过了一分钟才来的（选秀拿的），不是它换来的
    later = held((1, "BFSword SparringGloves"), (10, ""), *reforge[:2], (115, "GuinsoosRageblade"))
    assert later["3-1"][0] == "GuinsoosRageblade InfinityEdge"


def test_a_part_put_in_the_reforger_was_not_made_into_an_item(held):
    """刚带上大剑，两秒后拿拳套去重铸，换来了锁子甲：大剑还是散件，不是合成了无尽。"""
    found = held((1, "BFSword SparringGloves DA_Reforger"), (10, "SparringGloves DA_Reforger"), (12, ""), (13, "ChainVest"))
    assert found["2-6"][:2] == ("", "BFSword ChainVest")
    # 前面两秒里合成了无尽，再拿锁子甲去重铸：无尽还在
    found = held((1, "BFSword SparringGloves ChainVest DA_Reforger"), (10, "SparringGloves ChainVest DA_Reforger"), (11, "ChainVest DA_Reforger"), (13, ""), (14, "RecurveBow"))
    assert found["2-6"][:2] == ("InfinityEdge", "RecurveBow")


def test_the_reforger_can_change_a_component_first(held):
    """装备栏里的锁子甲重铸成反曲（只闪了一下，没认出来），再和早就带着的拳套合成轻语。"""
    found = held((1, "SparringGloves ChainVest DA_Reforger"), (10, "ChainVest DA_Reforger"), (50, "DA_Reforger"), (51, ""), (130, "LastWhisper"))
    assert found["2-6"][:2] == ("", "ChainVest SparringGloves") and found["2-7"] == found["3-1"] == ("LastWhisper", "", "")


def test_the_component_from_the_reforger_replaces_the_one_put_in(held):
    """换来的反曲看清楚了：锁子甲就没了，反曲不算新得到的；早就带着的反曲也不是拿回来的。"""
    start = (1, "SparringGloves ChainVest RecurveBow DA_Reforger"), (10, "ChainVest RecurveBow DA_Reforger"), (30, "ChainVest DA_Reforger")
    reforge = (50, "DA_Reforger"), (51, "RecurveBow"), (53, "")
    found = held(*start, *reforge)
    assert found["2-6"][1:] == ("ChainVest RecurveBow SparringGloves", "")
    assert found["2-7"] == found["3-5"] == ("", "RecurveBow RecurveBow SparringGloves", "")
    assert held(*start, *reforge, (130, "LastWhisper"))["2-7"] == ("LastWhisper", "RecurveBow", "")
    # 拿去重铸的那件早就带上了：是哪件看不出来，总归少了一件
    late = held((1, "ChainVest DA_Reforger"), (10, "DA_Reforger"), (50, ""), (51, "RecurveBow"), (53, ""))
    assert late["2-6"][1] == "ChainVest" and late["2-7"][1:] == ("RecurveBow", "")


def test_the_remover_gives_back_what_was_worn(held):
    found = held((1, "BFSword DA_ItemRemover"), (10, "DA_ItemRemover"), (124, ""), (126, "BFSword"))
    assert found["3-1"][2] == "" and found["3-2"] == ("", "BFSword", "")


def test_a_component_from_the_carousel_is_new_once(held):
    """选秀回合多出来的那件是新的；同一阶段后面再多出来的，是从英雄身上拿回来的。"""
    bars = (1, "BFSword"), (10, "")
    found = held(*bars, (270, "BFSword"), (275, ""), (285, "BFSword"))
    assert found["3-4"][2] == "BFSword" and found["3-5"][1:] == ("BFSword BFSword", "")


def played(zh, bought: dict[str, str], fought: dict[str, str], sold: dict[str, str] | None = None) -> dict[str, str]:
    """买了谁、打的时候看到谁（“Nasus2”是两星）、金币多了几块 → 每回合开始时手里各几张，写成“Nasus 2 Olaf 1”。"""
    rounds = []
    for k, stage in enumerate(STAGES):
        r = Round(stage, 40.0 * k, 40.0 * k + 40)
        r.bought = [ShopEvent(r.t0 + 5 + i, "buy", u) for i, u in enumerate(units(bought.get(stage, "")))]
        r.sales = [Sale(r.t0 + 20 + i, int(gold)) for i, gold in enumerate((sold or {}).get(stage, "").split())]
        r.fought = {units(name.rstrip("23"))[0]: int(name[-1]) if name[-1] in "23" else 1 for name in fought.get(stage, "").split()}
        if r.fought:
            r.board = BoardGuess(tuple(r.fought), {}, seen=tuple(r.fought))
        rounds.append(r)
    found, _ = hands(Game(rounds), zh)
    return {stage: " ".join(f"{u[3:-2]} {n}" for u, n in sorted(copies.items())) for stage, copies in zip(STAGES, found)}


def test_cards_not_used_for_a_while_were_sold(zh):
    """2-5 买的奥拉夫以后再没上过场，过两回合就不算在手里了；内瑟斯 3-3 又上场，一直算。"""
    found = played(zh, {"2-5": "Olaf Nasus Nasus"}, {"2-5": "Olaf Nasus", "3-3": "Nasus"})
    assert found["2-5"] == "" and found["2-6"] == found["2-7"] == "Nasus 2 Olaf 1" and found["3-1"] == found["3-5"] == "Nasus 2"


def test_three_of_a_kind_would_have_become_two_stars(zh):
    """买过三张，可是打的时候一直是一星：中间卖过，手里最多两张。看到两星的，至少有三张。"""
    assert played(zh, {"2-5": "Olaf Olaf Olaf"}, {"2-6": "Olaf", "2-7": "Olaf"})["2-6"] == "Olaf 2"
    assert played(zh, {"2-5": "Olaf"}, {"2-6": "Olaf2", "2-7": "Olaf2"})["2-7"] == "Olaf 3"
    assert played(zh, {"2-5": "Olaf Olaf Olaf"}, {})["2-6"] == "Olaf 3"                # 整局都没见过伤害统计，说不准


def test_gold_that_grows_by_itself_says_who_was_sold(zh):
    """金币多了几块，就是卖了值几块的牌：先猜这回合从场上下来的，再猜以后都没用过的，场上还在打的不算。"""
    bought = {"2-5": "Olaf Nasus Ashe", "2-6": "Sett"}                 # 奥拉夫、瑟提一费，内瑟斯、艾希二费
    fought = {"2-5": "Olaf Nasus", "2-6": "Olaf Nasus", "2-7": "Nasus Sett", "3-1": "Nasus Sett"}
    assert played(zh, bought, fought)["3-1"] == "Nasus 1 Olaf 1 Sett 1"
    found = played(zh, bought, fought, {"2-6": "2", "2-7": "1", "3-1": "7"})
    assert found["2-7"] == "Nasus 1 Olaf 1 Sett 1"                     # 卖的是一直没上场的艾希，不是内瑟斯
    assert found["3-1"] == found["3-2"] == "Nasus 1 Sett 1"            # 奥拉夫下了场就卖了；7 块对不上谁，是捡到的
    found = played(zh, {"2-5": "Olaf Olaf Olaf Ashe"}, {"2-5": "Olaf2", "2-6": "Nasus"}, {"2-6": "5"})
    assert found["2-6"] == "Ashe 1 Olaf 3" and found["2-7"] == "Nasus 1"                       # 两星奥拉夫 3 块，艾希 2 块
    assert [sale_value(1, 2), sale_value(2, 1), sale_value(2, 2), sale_value(4, 2), sale_value(1, 3)] == [3, 2, 5, 11, 9]


def test_gold_right_after_the_income_is_a_sale_only_when_someone_left(zh):
    """回合开头又多的一两块：这回合有人下场、价钱对得上才算卖牌，不然是发钱分几次到。"""
    def left(fought: str) -> tuple[str, int]:
        rounds = [Round("2-5", 0, 40), Round("2-6", 40, 80), Round("2-7", 80, 120)]
        rounds[0].bought = [ShopEvent(5, "buy", u) for u in units("Olaf Nasus")]
        rounds[1].sales = [Sale(41, 1, early=True)]
        for r, names in zip(rounds, ("Olaf Nasus", fought, fought)):
            r.fought = dict.fromkeys(units(names), 1)
            r.board = BoardGuess(tuple(r.fought), {}, seen=tuple(r.fought))
        copies, sold = hands(Game(rounds), zh)
        return " ".join(u[3:-2] for u in sorted(copies[2])), len(sold)

    assert left("Nasus") == ("Nasus", 1)                       # 奥拉夫（一费）下场了
    assert left("Olaf Nasus") == ("Nasus Olaf", 0)


def test_cards_still_needed_are_not_the_ones_sold(zh):
    """后面没再买过就又上了场的，手里一定还留着一张：3-1 多的 1 块不是卖了奥拉夫。有两张的可以卖一张。"""
    bought, fought = {"2-5": "Olaf Nasus Nasus"}, {"2-5": "Olaf Nasus", "2-6": "Sett", "3-1": "Nasus Olaf"}
    assert played(zh, bought, fought, {"2-6": "1"})["2-7"] == "Nasus 2 Olaf 1 Sett 1"
    assert played(zh, bought, fought, {"2-6": "2"})["2-7"] == "Nasus 1 Olaf 1 Sett 1"
    assert played(zh, {**bought, "2-7": "Olaf"}, fought, {"2-6": "1"})["2-7"] == "Nasus 2 Sett 1"        # 又买过，说不准：当他卖了


def test_one_card_of_the_right_price_beats_two_that_add_up(zh):
    """2-6 先后多了 2、2、1、1 块：两张二费（璐璐以后又买过，说不准）、两张一费，不是把两张一费凑成一次 2 块。"""
    bought = {"2-5": "Ashe Lulu Olaf Sett", "3-1": "Lulu"}
    fought = {"2-5": "Olaf Nasus", "2-6": "Nasus", "2-7": "Nasus", "3-1": "Nasus", "3-2": "Lulu Nasus"}
    assert played(zh, bought, fought, {"2-6": "2 2 1 1"})["2-7"] == "Nasus 1"


def test_the_first_stage_only_guesses_who_left_the_board(zh):
    """1-3 卖的多半是打野怪白拿的（看不到得到它）：从场上下来的才猜，备战席上后面还要用的不猜。"""
    varus, ziggs = units("Varus Ziggs")
    rounds = [Round("1-2", 0, 30), Round("1-3", 30, 60), Round("1-4", 60, 90), Round("2-1", 90, 150), Round("2-2", 150, 200)]
    rounds[0].board = BoardGuess((varus,), {varus: 1.0})
    rounds[1].bought, rounds[1].board = [ShopEvent(43, "buy", ziggs)], BoardGuess(units("Lux"), {})
    rounds[1].sales = [Sale(35, 1), Sale(58, 1)]
    rounds[3].bought = [ShopEvent(140, "buy", ziggs), ShopEvent(145, "buy", varus)]
    rounds[4].fought = {ziggs: 1, varus: 1}
    copies, sold = hands(Game(rounds), zh)
    assert [gone for _, gone in sold] == [((varus, 1),), ()]
    assert copies[2].get(ziggs) == 1 and varus not in copies[2]
