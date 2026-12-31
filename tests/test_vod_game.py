"""录像识别：一串读数 → 每回合的数据。读数是手写的，不做文字识别。"""

from __future__ import annotations

import json

import pytest

from vod_fake import en, item, table, trait_panel, unit, units, zh  # noqa: F401 — zh / en / table 是 fixture
from tft_helper.dev.follow import emblem_traits
from tft_helper.vod.board import BoardGuess, TraitCount
from tft_helper.vod.detail import story
from tft_helper.vod.game import (
    AugmentPick,
    Round,
    ShopEvent,
    Span,
    _full_height,
    _panel,
    _panels,
    _settle_stars,
    _spare,
    build,
    choices,
    game_over,
    healths,
    item_events,
    levels,
    likely_comp,
    match_items,
    match_picks,
    shop_events,
    spans,
    split_rounds,
    star_guess,
    teams,
    to_dict,
    top_two,
)
from tft_helper.vod.reader import Reading
from tft_helper.vod.report import clock, render, text, tinted


class Log:
    """按时间写读数。shop() 里的名字用空格分开，- 是空格子，? 是没认出来。"""

    def __init__(self, snap=None, table=None) -> None:
        self.snap, self.table = snap, table
        self.rows: list[Reading] = []

    def __call__(self, t: float, **values) -> "Log":
        self.rows += [Reading(t, kind, value) for kind, value in values.items()]
        return self

    def shop(self, t: float, names: str, gold: int | None = None) -> "Log":
        self.rows.append(Reading(t, "shop", [{"-": "", "?": None}.get(n, unit(n)) for n in names.split()]))
        return self(t, gold=gold) if gold is not None else self

    def board(self, t: float, names: str, *, missing: int = 0, emblems=()) -> "Log":
        on = units(names)
        panel = trait_panel(on, self.snap, self.table, emblems=emblems)
        self(t, traits={"rows": [[r.trait, r.count, r.active] for r in panel.rows], "hidden": panel.hidden, "missing": missing})
        return self(t, units=[len(on), len(on)])

    def team(self, t: float, names: str) -> "Log":
        """打完时的伤害统计，伤害高的在前。名字后面的数字是几星，不写是一星；? 是没认出来的那行。"""
        return self(t, team=[["", None] if n == "?" else [unit(n.rstrip("23")), int(n[-1]) if n[-1] in "23" else 1] for n in names.split()])


def kinds(events: list[ShopEvent]) -> list[str]:
    return [e.kind for e in events]


@pytest.fixture()
def costs(zh):
    return {u.id: u.cost for u in zh.units.values()}


# ---- 整理读数 ----------------------------------------------------------------


def test_a_blip_is_ignored(zh):
    log = Log()(0, level=5)(10, level=8)(11, level=5)(30, level=6)
    assert [(s.t0, s.t1, s.value) for s in spans(log.rows, "level", 40)] == [(0, 30, 5), (30, 40, 6)]


def test_levels_only_go_up():
    """画面糊的时候 Lvl. 7 会读成 1，有时一连十几秒；偶尔也会读大。等级不会降：留下说得通的，中间的接起来。"""
    log = Log()(0, level=1)(20, level=3)(60, level=1)(75, level=3)(90, level=5)(100, level=1)(103, level=5)(110, level=9)(114, level=6)(200, level=1)
    assert [(s.t0, s.t1, s.value) for s in levels(log.rows, 210)] == [(0, 20, 1), (20, 90, 3), (90, 114, 5), (114, 210, 6)]
    assert levels([], 10) == []


def test_rounds_only_move_forward():
    log = Log()(0, stage="2-1")(30, stage="2-2")(45, stage="2-7")(46, stage="2-2")(60, stage="2-3")(75, stage="1-3")(77, stage="2-3")(90, stage="2-5")
    assert [s.value for s in split_rounds(log.rows, 120)[0]] == ["2-1", "2-2", "2-3", "2-5"]
    assert len(split_rounds(log.rows, 120)) == 1


def test_a_new_game_starts_when_the_round_number_starts_over():
    log = Log()(0, stage="5-6")(40, stage="5-7")(80, stage="1-1")(100, stage="1-2")(120, stage="1-3")
    games = split_rounds(log.rows, 150)
    assert [[s.value for s in g] for g in games] == [["5-6", "5-7"], ["1-1", "1-2", "1-3"]]


def test_a_round_number_half_covered_for_a_moment():
    """鼠标挡住一半，“1-2”读成了“1-3”，几秒以后又读对了：不是开了新的一局，中间那回合也还在。"""
    for seen in (("1-1", "1-3", "1-2", "1-3", "1-4"), ("2-1", "2-4", "2-2", "2-3", "2-4")):
        log = Log()
        for t, stage in zip((0, 32, 37, 70, 110), seen):
            log(t, stage=stage)
        (timeline,) = split_rounds(log.rows, 150)
        assert [(s.value, s.t0) for s in timeline] == list(zip((seen[0], *seen[2:]), (0, 37, 70, 110)))


@pytest.mark.parametrize("seen, real", [
    # 来回闪了好几次、一次有七秒的
    ("0 1-1, 30 1-2, 50 1-3, 57 1-2, 63 1-3, 66 1-2, 73 1-3, 110 1-4", "0 1-1, 30 1-2, 73 1-3, 110 1-4"),
    # 真换过去才七秒，闪了一下上一回合：从真换过去的时候算起
    ("0 1-2, 44 1-3, 64 1-4, 71 1-3, 73 1-4, 110 2-1", "0 1-2, 44 1-3, 64 1-4, 110 2-1"),
    # 刚换过去的那一回合，后面又和再下一回合来回闪
    ("0 1-1, 30 1-2, 33 1-1, 40 1-2, 70 1-3, 75 1-2, 95 1-3, 120 1-4", "0 1-1, 40 1-2, 95 1-3, 120 1-4"),
    # 第二阶段起退回去待得久的可能是在回放，不当成认错了
    ("0 2-1, 30 2-2, 60 2-3, 70 2-2, 80 2-3, 120 2-5", "0 2-1, 30 2-2, 60 2-3, 120 2-5"),
])
def test_round_numbers_going_back_and_forth(seen, real):
    """两个回合号来回闪，其实只换过一次：从哪儿换认错的秒数最少，就从哪儿换。"""
    log = Log()
    for t, stage in map(str.split, seen.split(", ")):
        log(float(t), stage=stage)
    (timeline,) = split_rounds(log.rows, 150)
    assert ", ".join(f"{s.t0:g} {s.value}" for s in timeline) == real


def test_missing_rounds_are_accepted_when_they_last(zh):
    """主播切走了几回合：跳过去的回合停留够久就信。"""
    log = Log()(0, stage="2-1")(30, stage="3-3")(60, stage="3-5")
    assert [s.value for s in split_rounds(log.rows, 90)[0]] == ["2-1", "3-3", "3-5"]


# ---- 商店 --------------------------------------------------------------------


def test_buying_rolling_and_the_free_refresh(costs):
    log = Log().shop(1, "Sett Nasus Varus Kennen Elise", 20)
    log.shop(3, "Sett - Varus Kennen Elise", 18)            # 买了一张
    log.shop(5, "Galio Kayn KSante Taric Ziggs", 16)        # 搜牌
    log.shop(6, "Galio Kayn - - Ziggs", 12)                 # 一眼买了两张
    log.shop(41, "Lux Sett Annie Olaf Kayn", 19)            # 下一回合自动刷新
    log.shop(43, "Ashe Lulu Annie Olaf Sett", 17)
    events = shop_events(log.rows, [0, 40], costs)
    assert kinds(events) == ["buy", "roll", "buy", "buy", "refresh", "roll"]
    assert [e.unit for e in events if e.kind == "buy"] == list(units("Nasus KSante Taric"))


def test_locked_shop_has_no_refresh(costs):
    log = Log()(0, bar=True).shop(1, "Sett Nasus Varus Kennen Elise", 20)
    log.shop(50, "Galio Kayn KSante Taric Ziggs", 18)       # 第二回合开始 10 秒后才换：是搜牌
    assert kinds(shop_events(log.rows, [0, 40], costs)) == ["roll"]


def test_refresh_seen_late_after_looking_away(costs):
    """选秀时看不到商店，回来时已经刷新过了。"""
    log = Log()(0, bar=True).shop(1, "Sett Nasus Varus Kennen Elise", 20)(35, bar=False)(70, bar=True)
    log.shop(70, "Galio Kayn KSante Taric Ziggs", 25)
    assert kinds(shop_events(log.rows, [0, 40], costs)) == ["refresh"]


def test_purchase_hidden_by_a_fast_roll_is_found_from_the_gold(costs):
    log = Log().shop(10, "Sett Nasus Varus Jhin Elise", 30)
    log.shop(12, "Galio Kayn KSante Taric Ziggs", 24)       # 少了 6：刷新 2 + 4 费的烬
    log.shop(14, "Annie Kayn Ashe Taric Olaf", 19)          # 少了 5：刷新 2 + 一张 3 费，有两张 3 费说不清
    log.shop(16, "Lulu Lux Ashe Sett Olaf", 17)             # 只是刷新
    events = shop_events(log.rows, [0], costs)
    assert kinds(events) == ["buy", "roll", "maybe", "roll", "roll"]
    assert events[0].unit == unit("Jhin") and events[0].guessed
    assert set(events[2].options) == set(units("Galio KSante"))


def test_covered_cards_are_not_purchases(costs):
    log = Log().shop(10, "Sett Nasus Varus Jhin Elise", 30)
    log.shop(12, "Sett Nasus Varus - Elise").shop(13, "Sett Nasus Varus Jhin Elise")    # 被挡了一下又出来
    log.shop(14, "Sett ? Varus Jhin Elise").shop(15, "Sett Nasus Varus Jhin Elise")     # 一格没认出来
    log.shop(16, "Sett Olaf Varus Jhin Elise").shop(17, "Sett Nasus Varus Jhin Elise")  # 一格认错了又改回来
    assert shop_events(log.rows, [0], costs) == []


# ---- 装备 --------------------------------------------------------------------


def bench(names: str) -> list[str]:
    return ["" if n == "?" else item(n) for n in names.split()]


def test_items_gained_used_and_crafted(zh):
    log = Log()(0, items=bench("BFSword"))(10, items=bench("BFSword SparringGloves ChainVest"))
    log(20, items=bench("ChainVest"))                       # 大剑 + 拳套一起没了：合成无尽
    log(25, items=bench("?"))                               # 被说明框挡住，过几秒就好：不算
    log(30, items=bench(""))                                # 给了英雄一件锁子甲
    log(40, items=bench("BFSword RecurveBow"))(50, items=bench("GiantSlayer"))   # 在装备栏里合
    events = [(e.kind, e.item) for e in item_events(log.rows, zh, 60)]
    assert events == [
        ("gain", item("BFSword")), ("gain", item("SparringGloves")), ("gain", item("ChainVest")),
        ("craft", "DA_InfinityEdge"), ("use", item("ChainVest")),
        ("gain", item("BFSword")), ("gain", item("RecurveBow")), ("craft", "DA_GiantSlayer")]


def test_a_slot_that_is_never_recognised_does_not_hide_the_others(zh):
    """装备栏里一直有一件认不出来的东西：别的装备照样记。"""
    log = Log()(0, items=bench("BFSword"))(20, items=bench("BFSword ?"))
    log(40, items=bench("BFSword ? ChainVest"))(43, items=bench("? ChainVest"))      # 只停 3 秒也算，认不出来的还是那一格
    log(46, items=bench("? ? ?"))(48, items=bench("? ChainVest"))                    # 说明框挡了 2 秒
    events = [(e.t, e.kind, e.item) for e in item_events(log.rows, zh, 60)]
    assert events == [(0, "gain", item("BFSword")), (40, "gain", item("ChainVest")), (43, "use", item("BFSword"))]


def test_emblems_point_at_their_traits(zh):
    found = emblem_traits(zh)
    assert found["DA_Mosher19_Emblem"] == "DA_Mosher19"
    assert found["TFT_Emblem_CHANGEME"] == "DA_Prodigy19"   # 编号里看不出来的，按名字“天才纹章”对
    assert len(found) == sum(i.kind == "emblem" for i in zh.items.values())


# ---- 一整局 ------------------------------------------------------------------


@pytest.fixture()
def game(zh, table):
    log = Log(zh, table)(0, stage="2-1", bar=True, level=4, health=[100, 1]).shop(1, "Sett Nasus Varus Kennen Elise", 10)
    log.board(1, "Olaf Taric").shop(4, "Sett - Varus Kennen Elise", 8).board(5, "Olaf Taric Nasus")
    log(8, items=bench("BFSword"))
    log(40, stage="2-2", health=[92, 3]).shop(40, "Galio Kayn KSante Taric Ziggs", 13)
    log.shop(43, "Lux Sett Annie Olaf Kayn", 8)             # 买完一张 3 费立刻刷新，不知道是加里奥还是奎桑提
    log.board(45, "Olaf Taric Nasus KSante")
    log(80, stage="2-3")(80, bar=False)(81, choice={"kind": "augment", "cards": ["DA_BeltSmith1", "DA_EpicRolldown", "DA_TheTraitTree"]})
    log(85, choice={"kind": "augment", "cards": ["DA_BeltSmith1", "DA_ClearMind", "DA_TheTraitTree"]})
    log(95, bar=True, choice=None, level=6)(97, augments=[["DA_ClearMind", "DA_Cloning"]])
    log.shop(96, "Thresh Mel Jhin Sett Olaf", 50).shop(100, "- - - Sett Olaf", 38)
    log(101, items=bench("BFSword ChainVest"))(110, items=bench(""))
    log.board(105, "KSante Nasus Thresh Mel Jhin Galio")
    games = build(log.rows, zh, table, 140.0)
    assert len(games) == 1
    return games[0]


def test_whole_game(game, zh):
    first, second, third = game.rounds
    assert [r.stage for r in game.rounds] == ["2-1", "2-2", "2-3"]
    assert (first.level, first.gold_start, first.gold_end, first.health, first.rank) == (4, 10, 8, 100, 1)
    assert set(first.board.units) == set(units("Olaf Taric Nasus"))
    assert [e.unit for e in first.bought] == [unit("Nasus")]
    assert [(e.kind, e.item) for e in first.items] == [("gain", item("BFSword"))]
    assert first.bench == (item("BFSword"),)

    # 说不清买的是加里奥还是奎桑提，但场上多出来的是奎桑提
    assert second.rolls == 1 and [(e.unit, e.guessed) for e in second.bought] == [(unit("KSante"), True)]
    assert second.entered == units("KSante") and second.left == () and not second.turn

    assert (third.level_start, third.level) == (4, 6) and third.gold_start == 50 and third.gold_end == 38
    assert set(third.entered) == set(units("Thresh Mel Jhin Galio")) and set(third.left) == set(units("Olaf Taric"))
    assert third.turn
    assert third.comp == "431004" and third.comp_hits == 6       # 古典乐 锤石
    assert [(e.kind, e.item) for e in third.items] == [("gain", item("ChainVest")), ("craft", "DA_EdgeOfNight")]
    assert game.last_rank == 3
    assert game.copies[unit("Nasus")] == 1


def test_gold_is_read_when_the_choice_is_over(zh, table):
    """开头在选海克斯，看不到金币：用选完那一刻的，不用上回合剩下的，也不用后来卖牌、捡钱多出来的。"""
    log = Log(zh, table)(0, stage="3-1", bar=True, gold=50, level=6)(40, stage="3-2", bar=False)(50, bar=True)(50.5, gold=48)(53, gold=55)
    log(80, stage="3-3", gold=60)(83, gold=61)(90, gold=20)
    rounds = build(log.rows, zh, table, 120)[0].rounds
    assert [r.gold_start for r in rounds] == [50, 48, 60]


def test_shop_batches_and_cards_sold(zh, table):
    """商店里出现过哪几批、金币自己多了几次。回合开头发的钱不算卖牌，同一眼里又卖又买的把买的钱加回来。"""
    log = Log(zh, table)(0, stage="4-1", bar=True).shop(0, "Sett Nasus Varus Kennen Elise", 20)(12, gold=22)
    log.shop(15, "Galio Kayn KSante Taric Ziggs", 20).shop(20, "- Kayn KSante Taric Ziggs", 21)(39.5, gold=30)
    log(40, stage="4-2").shop(41, "Lux Sett Annie Olaf Kayn", 41)(50, gold=45)(60, bar=False)(70, bar=True)(70.5, gold=52)
    first, second = build(log.rows, zh, table, 80)[0].rounds
    assert [(o.kind, o.units[0]) for o in first.offers] == [("still", unit("Sett")), ("roll", unit("Galio"))]
    assert [(o.t, o.kind) for o in second.offers] == [(41, "refresh")]
    assert [(x.t, x.gold) for x in first.sales] == [(12, 2), (20, 1 + 3)]                # 买加里奥花了 3 块，金币却多了 1 块
    assert [(x.t, x.gold) for x in second.sales] == [(50, 4)]


def test_each_batch_is_drawn_at_the_level_of_that_moment(zh, table):
    """等级一秒才看一次，升完级马上搜的也算新的那一级；快开打才升级的，这回合占得最久的还是升级以前的。"""
    log = Log(zh, table)(0, stage="4-1", bar=True, level=7).shop(0, "Sett Nasus Varus Kennen Elise", 60)
    log.shop(5, "Galio Kayn KSante Taric Ziggs", 58)(28.3, gold=40).shop(29, "Lux Sett Annie Olaf Kayn", 38)(29.6, level=8).shop(31, "Braum Nasus Lulu Varus Elise", 36)
    log(40, stage="4-2").shop(41, "Lux Sett Annie Olaf Kayn", 41)
    first, second = build(log.rows, zh, table, 80)[0].rounds
    assert [(o.kind, o.level) for o in first.offers] == [("still", 7), ("roll", 7), ("roll", 8), ("roll", 8)] and (first.level_start, first.level) == (7, 7)
    assert [(o.kind, o.level) for o in second.offers] == [("refresh", 8)]
    assert [o.level for r in build(Log(zh, table)(0, stage="4-1", bar=True).shop(5, "Sett Nasus Varus Kennen Elise").rows, zh, table, 20)[0].rounds for o in r.offers] == [None]


def test_an_augment_that_takes_gold_is_not_a_roll(costs):
    """选海克斯时看不到商店，选完已经自动刷新过了：金币变少是海克斯扣的。"""
    log = Log()(0, bar=True).shop(1, "Sett Nasus Varus Kennen Elise", 50)(40, bar=False)(62, bar=True)
    log.shop(62.4, "Galio Kayn KSante Taric Ziggs", 48).shop(66, "Lux Sett Annie Olaf Kayn", 46)
    assert kinds(shop_events(log.rows, [0, 40], costs)) == ["refresh", "roll"]


def _sold(log: Log, zh, table, end: float) -> list[tuple[float, int, bool]]:
    return [(x.t, x.gold, x.early) for r in build(log.rows, zh, table, end)[0].rounds for x in r.sales]


def test_a_card_sold_and_another_bought_right_away(zh, table):
    """卖了 4 块、半秒后又花 4 块，金币闪一下又变回来：买牌对得上，是真的。对不上的还是认错。"""
    log = Log(zh, table)(0, stage="4-6", bar=True).shop(1, "Jhin Nasus Varus Kennen Elise", 6)
    log(17, gold=10).shop(17.5, "- Nasus Varus Kennen Elise", 6)(25, gold=8)(25.4, gold=6)
    assert _sold(log, zh, table, 40) == [(17, 4, False)]
    assert [e.unit for e in build(log.rows, zh, table, 40)[0].rounds[0].bought] == [unit("Jhin")]


def test_a_roll_already_paid_is_not_added_to_the_next_sale(zh, table):
    log = Log(zh, table)(0, stage="4-5", bar=True).shop(1, "Sett Nasus Varus Kennen Elise", 20)
    log.shop(10, "Galio Kayn KSante Taric Ziggs", 18)(10.1, gold=19)                         # 搜牌扣过了，再多 1 块
    log.shop(20, "Braum Sett Annie Olaf Kayn", 20)                                           # 卖 3 块马上搜牌：只看到多了 1 块
    log(30, gold=23).shop(30.1, "- Sett Annie Olaf Kayn")(30.2, gold=20)                     # 卖了再买，商店先变、金币晚一帧才少
    log.shop(35, "Galio Nasus KSante Taric Ziggs", 19)(35.1, gold=20)                        # 搜牌时正好捡到 1 块，马上又捡到 1 块
    assert _sold(log, zh, table, 40) == [(10.1, 1, False), (20, 3, False), (30, 3, False), (35, 1, False), (35.1, 1, False)]


def test_a_card_sold_just_after_the_income(zh, table):
    """回合开头几秒里最多的那一笔是发的钱，在它前面的是上一回合赢的。刚发完一秒以内又多的是捡到的，再往后是手快卖了牌。"""
    log = Log(zh, table)(0, stage="4-2", bar=True).shop(1, "Sett Nasus Varus Kennen Elise", 10)
    log(38, gold=11)(40, stage="4-3", gold=17)(40.7, gold=19)(41.7, gold=20)(50, gold=24)
    assert _sold(log, zh, table, 80) == [(40.7, 2, True), (41.7, 1, False), (50, 4, False)]
    assert [r.gold_start for r in build(log.rows, zh, table, 80)[0].rounds] == [10, 17]      # 捡到的、卖牌的不算
    log(69.4, gold=25).team(70, "Nasus Varus")(72, gold=26)                                  # 打完那一刻多的 1 块是打赢给的
    assert _sold(log, zh, table, 80) == [(40.7, 2, True), (41.7, 1, False), (50, 4, False), (72, 1, False)]


def test_three_gold_at_once_is_not_picked_up(zh, table):
    """钱是一枚一枚捡的：刚发完就一下多了 3 块，是手快卖了牌。"""
    log = Log(zh, table)(0, stage="4-2", bar=True).shop(1, "Sett Nasus Varus Kennen Elise", 10)
    log(40, stage="4-3", gold=17)(40.9, gold=20)
    assert _sold(log, zh, table, 80) == [(40.9, 3, False)]


def test_gold_right_after_the_carousel(zh, table):
    """选秀时发的钱，回来的那一刻才看到。搜牌的同时捡到钱，一笔都不多加。选秀那回合没看到过金币，就是不知道。"""
    log = Log(zh, table)(0, stage="4-3", bar=True).shop(1, "Sett Nasus Varus Kennen Elise", 8)(38, bar=False)(40, stage="4-4")
    log(79.9, bar=True, gold=13)(80, stage="4-5").shop(80, "Galio Kayn KSante Taric Ziggs")(80.7, gold=14)(81.1, gold=17)(82.3, gold=18)
    log.shop(82.4, "Lux Sett Annie Olaf Kayn", 17)(82.5, gold=18)(90, gold=21)
    assert _sold(log, zh, table, 120) == [
        (80.7, 1, True), (81.1, 3, False), (82.3, 1, False), (82.4, 1, False), (82.5, 1, False), (90, 3, False)]
    (game,) = build(log.rows, zh, table, 120)
    assert [r.gold_start for r in game.rounds] == [8, None, 13]
    first = next(line for line in story(game, "4-5", log.rows, zh).splitlines() if "刷新" in line)
    assert first.endswith("｜剩 18 金")


def test_a_board_without_traits_is_taken_from_the_faces(zh, table):
    """第一阶段没有羁绊栏：打完时场上几个都看到了就用它，没看全的不用。"""
    log = Log(zh, table)(0, stage="1-2", bar=True, units=[1, 1]).team(38, "Varus")(40, stage="1-3", units=[2, 2]).team(78, "Varus ?")(80, stage="1-4")
    boards = [r.board for r in build(log.rows, zh, table, 120)[0].rounds]
    assert boards[0].units == boards[0].seen == units("Varus") and boards[0].agrees and boards[1:] == [None, None]


def test_augment_choice_remembers_rerolls_and_the_pick(game):
    (pick,) = game.picks
    assert pick.stage == "2-3" and pick.kind == "augment"
    assert pick.offered == (("DA_BeltSmith1",), ("DA_EpicRolldown", "DA_ClearMind"), ("DA_TheTraitTree",))
    assert pick.last == ("DA_BeltSmith1", "DA_ClearMind", "DA_TheTraitTree") and pick.rerolls == 1
    assert pick.picked == "DA_ClearMind" and game.augments == ("DA_ClearMind",)
    assert round(pick.t1 - pick.t0) == 14


def test_a_choice_closed_to_look_at_the_board_is_still_the_same_one():
    """三选一可以收起来看棋盘，再打开还是同一次，换牌加在一起；锻造器一个接一个开的，是好几次。"""
    show = lambda t, *cards, kind="augment": log(t, choice={"kind": kind, "cards": list(cards)})  # noqa: E731
    log = Log()
    show(10, "A", "B", "C"), show(12, "A", "D", "C")
    log(20, choice=None)
    show(24, "E", "D", "C"), show(30, "E", "D")(33, choice=None)          # 一打开就又换了一张；后来有一张没认出来
    show(36, "E", "D", "C")(50, choice=None)
    show(300, "C", "F", "G")(320, choice=None)                            # 下一次里碰巧有一张见过的
    picks = choices(log.rows, 900)
    assert [(p.t0, p.t1, p.last, p.rerolls) for p in picks] == [(10, 50, ("E", "D", "C"), 2), (300, 320, ("C", "F", "G"), 0)]

    log = Log()
    show(10, "Bow", "Rod", "Belt", kind="item")(14, choice=None)
    show(15, "Bow", "Rod", "Belt", kind="item")(18, choice=None)
    show(19, "Bow", "Rod", "Cloak", kind="item")(22, choice=None)
    assert [(p.t0, p.t1) for p in choices(log.rows, 900)] == [(10, 18), (19, 22)]

    log = Log()                                                           # 面板开着时可以把一件拖出来，那个位置就空了
    show(10, "Rod", "Cloak", "Vest", kind="item"), show(12, "Bow", "Rod", "Cloak", "Vest", kind="item")
    show(14, "Bow", "Rod", "Vest", kind="item")(16, choice=None)
    assert [(p.last, p.rerolls) for p in choices(log.rows, 900)] == [(("Bow", "Rod", "Cloak", "Vest"), 0)]


def test_the_item_taken_is_the_one_that_appears_on_the_bench(zh, table):
    """选装备选了哪件：面板关上以后装备栏里多出来的、面板上有的那件。接着又开了一个的，各认各的；没多出来的写没看清。"""
    sword, vest, gloves, cloak = (item(i) for i in ("BFSword", "ChainVest", "SparringGloves", "NegatronCloak"))
    show = lambda t, *cards: log(t, bar=False)(t, choice={"kind": "item", "cards": list(cards)})  # noqa: E731
    log = Log(zh, table)(0, stage="3-1", bar=True, level=6)(1, items=bench("BFSword"))
    show(10, sword, vest, gloves)(13, choice=None)
    show(14, vest, cloak)(14.5, items=bench("BFSword ChainVest"))(17, choice=None, bar=True)(18, items=bench("BFSword ChainVest NegatronCloak"))
    show(30, sword, gloves)(33, choice=None, bar=True)(60, items=bench("BFSword ChainVest NegatronCloak SparringGloves"))
    show(62, "DA_InfinityEdgeRadiant", "DA_BlueBuffRadiant")(65, choice=None, bar=True)                  # 光明版在装备栏里认成了普通的
    log(66, items=[*bench("BFSword ChainVest NegatronCloak SparringGloves"), "DA_InfinityEdge"])
    game = build(log.rows, zh, table, 80)[0]
    assert [(p.kind, p.stage, p.picked) for p in game.picks] == [
        ("item", "3-1", vest), ("item", "3-1", cloak), ("item", "3-1", None), ("item", "3-1", "DA_InfinityEdgeRadiant")]
    assert "选装备：" in text(game, zh) and "，选了 锁子甲" in text(game, zh) and "选装备" in story(game, "3-1", log.rows, zh)


@pytest.mark.parametrize(("rows", "picked"), [
    # 面板开着时重铸出来的那件，面板上也有
    ({"0": "NeedlesslyLargeRod", "8": "GiantsBelt", "12.4": "GiantsBelt TearOfTheGoddess"}, "TearOfTheGoddess"),
    # 面板开着时用掉了一把，关上又来一把：前后件数一样
    ({"0": "BFSword", "7": "", "12": "BFSword"}, "BFSword"),
    # 一拿到就拖给英雄：只看到一眼，还没把握
    ({"0": "RecurveBow", "12.2": "RecurveBow ?BFSword", "13": "RecurveBow"}, "BFSword"),
    # 关上时鼠标盖着一格，后来看清了：不是刚拿的
    ({"0": "BFSword", "10": "-", "13": "BFSword"}, None),
    # 一下多了两件，面板上都有：不猜
    ({"0": "", "12.4": "BFSword GiantsBelt"}, None),
    # 中间有一眼认错了，没把握；过了两秒又得到一件，面板上也有：是先出现的、有把握的那件
    ({"0": "", "12.2": "?GiantsBelt", "12.6": "BFSword", "14.5": "BFSword TearOfTheGoddess"}, "BFSword"),
    # 隔了很久才多出来的是别的
    ({"0": "", "40": "BFSword"}, None),
])
def test_which_item_was_taken_is_judged_by_the_bench_as_the_panel_closes(rows, picked):
    ids = lambda names: [("?" if n[0] == "?" else "") + item(n.lstrip("?")) if n != "-" else "" for n in names.split()]  # noqa: E731
    log = Log()(5, choice={"kind": "item", "cards": [item(i) for i in ("BFSword", "GiantsBelt", "TearOfTheGoddess")]})(12, choice=None)
    for t, names in rows.items():
        log(float(t), items=ids(names))
    (pick,) = picks = choices(log.rows, 60)
    match_items(picks, log.rows)
    assert pick.picked == (item(picked) if picked else None)


def test_a_plus_sign_missed_for_a_moment_is_not_a_reroll():
    """同一格里只差“+”“II”的是同一张，后面的记号来回认错：不算换牌，留看得最久的那种。"""
    names = {"A": "弈子配送+", "a": "弈子配送", "B2": "纵深 II", "B3": "纵深 III", "C": "羁绊树", "D": "投资策略"}
    show = lambda t, *cards: log(t, choice={"kind": "augment", "cards": list(cards)})  # noqa: E731
    log = Log()
    show(10, "a", "B3", "C"), show(10.6, "A", "B2", "C"), show(12, "A", "B3", "D"), show(15, "a", "B3"), show(15.6, "A", "B3", "D")
    log(16, choice=None)
    (pick,) = choices(log.rows, 60, names.get)
    assert pick.last == ("A", "B3", "D") and pick.rerolls == 1 and pick.offered[2] == ("C", "D")


def test_an_augment_seen_in_the_grass_is_not_owned():
    """还没选海克斯时草地上认出来一个，后来又有一次多认出一个：海克斯只会越来越多，和后面对不上的不算。"""
    cards = {"kind": "augment", "cards": ["DA_BeltSmith1", "DA_ClearMind", "DA_TheTraitTree"]}
    log = Log()(9, augments=[[], [], [], ["DA_AllThatShimmers"]])(60, choice=cards)(70, choice=None)(72, augments=[["DA_ClearMind"]])
    log(200, augments=[[], ["DA_ClearMind"], ["DA_AllThatShimmers"]])(203, augments=[["DA_ClearMind"]])
    log(300, augments=[["DA_ClearMind"], ["DA_BeltSmith1"]])
    picks = choices(log.rows, 500)
    assert match_picks(picks, log.rows, 500) == ("DA_ClearMind", "DA_BeltSmith1") and picks[0].picked == "DA_ClearMind"


def test_it_says_so_when_the_board_has_more_units_than_it_found(zh, table):
    """羁绊栏说不出同一个英雄上了两个：人数对不上时写出来，不装作全认出来了。"""
    log = Log(zh, table)(0, stage="2-1", bar=True).shop(1, "Olaf Taric Vi - -").board(5, "Olaf Taric")
    log(6, units=[3, 3])(39, units=[2, 2])(40, stage="2-2").board(41, "Olaf Taric")      # 39 秒的人数已经是下一回合的
    game = build(log.rows, zh, table, 80)[0]
    assert [r.unseen for r in game.rounds] == [1, 0] and to_dict(game, zh)["rounds"][0]["unseen"] == 1
    assert "还有 1 个没推出来" in text(game, zh) and render(game, zh, title="t").count("没推出来") == 1


def test_an_augment_icon_lost_later_is_filled_in_from_the_pick(zh):
    """图标后来认不出来的那个海克斯，用三选一时认出来的补上；从头到尾都没认出来的就空着，不影响别的。"""
    cards = {"kind": "augment", "cards": ["DA_BeltSmith1", "DA_ClearMind", "DA_TheTraitTree"]}
    log = Log()(0, augments=[["DA_EpicRolldown"]])(10, choice=cards)(20, choice=None)
    log(22, augments=[["DA_EpicRolldown"], ["DA_ClearMind"]])(30, augments=[["DA_EpicRolldown"], []])
    log(60, augments=[["DA_EpicRolldown"], [], ["DA_BeltSmith1"]])
    picks = choices(log.rows, 100)
    assert match_picks(picks, log.rows, 100) == ("DA_EpicRolldown", "DA_ClearMind", "DA_BeltSmith1")
    assert picks[0].picked == "DA_ClearMind"
    assert match_picks([], log.rows, 100) == ("DA_EpicRolldown", "DA_BeltSmith1")


def test_copies_sold_again_do_not_make_three_stars():
    """买过 11 张，打的时候还是两星：卖掉过，手里最多 8 张。开打以后又买到的第九张照样算。"""
    kennen = unit("Kennen")

    def stars(copies: int, late: int) -> list[int]:
        bought = [ShopEvent(1 + k, "buy", kennen) for k in range(copies)] + [ShopEvent(35, "buy", kennen)] * late
        rounds = [Round(stage, k * 40, k * 40 + 40, set_at=k * 40 + 30, board=BoardGuess((kennen,), {kennen: 1.0})) for k, stage in enumerate(("4-1", "4-2", "4-3"))]
        rounds[0].bought, rounds[0].fought = bought, {kennen: 2}
        _settle_stars(rounds)
        return [r.stars[kennen] for r in rounds]

    assert stars(11, 0) == [2, 2, 2] and stars(8, 1) == [2, 3, 3]


def test_the_game_ends_when_the_place_is_shown(zh, table):
    """出局以后画面上还会跳出下一回合，那不是自己的；最后的棋盘照结算页上看到的头像来定。"""
    log = Log(zh, table)(0, stage="4-6", bar=True, level=8, health=[24, 6]).shop(1, "Thresh Mel Jhin Taric Zac", 50)
    log.board(5, "Thresh Mel Jhin Taric Nasus KSante")
    log(40, stage="4-7").board(45, "Thresh Mel Jhin Taric Nasus KSante")
    log(66, bar=False)(68, health=[-8, 6])(80, result={"place": 6})(82, stage="5-1")(84, health=[0, 6])
    log(90, result={"place": 6, "units": ["DA_Thresh19", "", "DA_Zac19"], "more": 0})
    (game,) = build(log.rows, zh, table, 100.0)
    assert [r.stage for r in game.rounds] == ["4-6", "4-7"] and game.place == 6 and game.t1 == 68
    assert game.final == units("Thresh Zac") and unit("Zac") in game.rounds[-1].board.units    # 塔里克和扎克羁绊一样
    assert game.rounds[-1].health == 24 and "最后第 6 名" in text(game, zh) and "最后第 6 名" in render(game, zh, title="t")
    assert to_dict(game, zh)["place"] == 6 and [u["name"] for u in to_dict(game, zh)["final"]] == ["锤石", "扎克"]


def test_health_covered_by_a_champion_panel():
    """点开两星的英雄看说明：血量被盖住，两颗星认成 11。看得再久，也还是原来那个血量。"""
    log = Log()(0, health=[100, 4])(20, health=[11, 2])(24, health=[1, 3])(40, health=[100, 5])(60, health=[88, 5])(90, health=[88, 6])
    assert [(s.t0, s.t1, s.value) for s in healths(log.rows, 100)] == [
        (0, 40, [100, 4]), (40, 60, [100, 5]), (60, 90, [88, 5]), (90, 100, [88, 6])]
    # 盖住的时候正好掉了血：回来是比原来少一点的数，中间的 1 也不算。有的海克斯会回一两点血，那是真的
    assert [(s.t0, s.value[0]) for s in healths(Log()(0, health=[88, 3])(30, health=[1, 3])(38, health=[83, 3]).rows, 90)] == [(0, 88), (38, 83)]
    assert [s.value[0] for s in healths(Log()(0, health=[31, 3])(30, health=[14, 3])(60, health=[16, 3]).rows, 90)] == [31, 14, 16]
    # 一直没变回去的是真的掉血了
    assert [s.value[0] for s in healths(Log()(0, health=[40, 4])(50, health=[11, 4])(100, health=[3, 7]).rows, 150)] == [40, 11, 3]
    # 列表里别人的名字隔一会儿就认成一次 11，有时比那回合真的血量看到得还久：前后说不通，都不要
    name = Log()(0, health=[76, 5])(60, health=[11, 5])(140, health=[53, 6])(240, health=[11, 6])(300, health=[41, 6])(330, health=[11, 6])(400, health=[23, 7])
    assert [(s.t0, s.value[0]) for s in healths(name.rows, 500)] == [(0, 76), (140, 53), (300, 41), (400, 23)]
    # 真的血量每次只露出来几秒，11 一次能看到将近一分钟，后面接的又正好是没多几点的 21
    brief = [(0, 76), (60, 53), (65, 11), (105, 53), (110, 11), (160, 45), (170, 11), (210, 41), (212, 11), (268, 31), (275, 11), (320, 23), (330, 11), (370, 21), (380, 11)]
    log = Log()
    for t, hp in brief:
        log(t, health=[hp, 5])
    assert [*dict.fromkeys(s.value[0] for s in healths(log.rows, 385))] == [76, 53, 45, 41, 31, 23, 21, 11]
    assert [s.value[0] for s in healths(Log()(0, health=[11, 5])(40, health=[100, 1])(300, health=[90, 1]).rows, 400)] == [100, 90]     # 一开始就认错的
    # 前面认错过 1，后来真的只剩 1 血，中间又闪过一次别的数：真的 1 还是 1
    log = Log()
    for t, hp in [(0, 60), (50, 1), (60, 45), (110, 1), (118, 30), (170, 15), (230, 1), (300, 9), (302, 1)]:
        log(t, health=[hp, 4])
    assert [*dict.fromkeys(s.value[0] for s in healths(log.rows, 345))] == [60, 45, 30, 15, 1]
    # 只剩 8 血，8 时不时认成 1，1 看到得还更久：都是 8，一掉到一位数就先认成 1 的那几秒也是。出局前闪过一下 131 也一样
    for flash in ([], [(238, 131)]):
        log = Log()
        for t, hp in [(0, 40), (60, 15), (100, 1), (120, 8), (122, 1), (180, 8), (183, 1), *flash, (240, 0)]:
            log(t, health=[hp, 3])
        assert [(s.t0, s.value[0]) for s in healths(log.rows, 245) if s.value[0] != 8] == [(0, 40), (60, 15), (240, 0)]
        assert next(s.t0 for s in healths(log.rows, 245) if s.value[0] == 8) == 100
    assert [s.value[0] for s in healths(Log()(0, health=[60, 5])(300, health=[40, 5])(500, health=[55, 5])(700, health=[50, 5]).rows, 900)] == [60, 40, 55, 50]     # 真的回了 15 点


def test_misread_health_does_not_end_the_game():
    """血量读成负的，但自己的商店后来还在：没有出局。"""
    log = Log()(0, bar=True, health=[30, 4])(10, bar=False, health=[-3, 4])(20, bar=True, health=[27, 4])
    assert game_over(log.rows, 0, 60) is None
    assert game_over(log(50, bar=False)(52, health=[-5, 7]).rows, 0, 60) == 52
    assert game_over(Log()(0, bar=True)(30, result={"place": 1}).rows, 0, 60) == 30      # 吃鸡：血量没归零，看写的名次


def test_top_two_go_straight_back_to_the_lobby(zh, table):
    """只剩两个人时打完，整局就结束了，没有“第几名”的大字：看最后还有没有血。时间照真实录像上的。

    排队时乱认的、下一局刚开始的血量（比 1-1 早不到一秒），都不是这一局的；血量没了以后自己那一行还会往上跳。"""
    log = Log(zh, table)(0, stage="6-2", bar=True, level=8, health=[40, 1])(60, stage="6-3", health=[31, 2])(127, bar=False)
    log(588.7, health=[100, 4])(589.5, stage="1-1", bar=False, health=[100, 4])(610, bar=True, level=3)(630, stage="1-2")
    log(690, stage="1-3")(737, bar=False)(739, health=[-1, 2])(741, health=[-1, 1])(803, health=[2, 5])
    first, second = build(log.rows, zh, table, 806.0)
    assert (first.place, first.over, first.t1, first.last_rank) == (1, True, 127, 2)          # 最后一眼排第二，可是还活着
    assert [(r.stage, r.t1 - r.t0, r.health, r.level) for r in first.rounds] == [("6-2", 60, 40, 8), ("6-3", 67, 31, 8)]
    assert (second.place, second.over, second.t1, second.last_rank) == (2, True, 739, 2)
    assert [r.health for r in second.rounds] == [100, 100, 100]
    assert "最后第 1 名" in text(first, zh) and "最后第 2 名" in text(second, zh)

    # 录像在这里断了：还不知道打完没有
    (cut,) = build([r for r in log.rows if r.t < 130], zh, table, 150.0)
    assert (cut.place, cut.over, cut.last_rank) == (None, False, 2)
    # 去看别人看了很久，又回来了
    (looking,) = build(Log(zh, table)(0, stage="6-2", bar=True)(60, stage="6-3")(65, bar=False)(130, bar=True).rows, zh, table, 140.0)
    assert not looking.over
    # 排在第二以后，没等大字出来就走了
    assert top_two(12, 3) is None and top_two(-4, 5) is None and top_two(-4, None) is None


def test_the_last_blow_is_seen_only_once(zh, table):
    """出局那一下常常是最后一眼，或者只有几秒：后面跟着的是认错的数、别的行。没了就是没了，不能当成还活着、拿了第一。"""
    start = lambda: Log(zh, table)(0, stage="5-5", bar=True, level=8, health=[9, 6])(50, bar=False)  # noqa: E731
    last = lambda log, end=140.0: build(log.rows, zh, table, end)[0]  # noqa: E731
    end = last(start()(52, health=[9, 1])(60, health=[-1, 2]))
    assert (end.place, end.over, end.t1, end.last_rank) == (2, True, 60, 2)
    # 负号没认出来，又认成 1，自己那一行还往上跳：排第几照刚没的那一眼
    jumpy = last(start()(60, health=[-1, 6])(64, health=[1, 3])(66, health=[1, 2])(68, health=[-1, 6]))
    assert jumpy.over and jumpy.last_rank == 6 and jumpy.place in (None, 6)


def test_a_level_can_jump(zh, table):
    """“时间跳跃”三回合不能买牌，然后一次给 32 经验：从 3 级直接升到 6 级，后面的也照样认。"""
    log = Log(zh, table)(0, stage="2-3", bar=True, level=3)(40, stage="2-5", level=6)(80, stage="2-6")(120, stage="2-7", level=7)
    assert [r.level for r in build(log.rows, zh, table, 160.0)[0].rounds] == [3, 6, 6, 7]


def test_board_size_counts_the_extra_slots(zh, table):
    """海克斯给了额外人口：看不到“8/8”的那回合（特效挡住了），也按等级加上多出来的算。"""
    log = Log(zh, table)(0, stage="3-5", bar=True, level=6)(2, units=[8, 8])(40, stage="3-6", level=7)(42, units=[9, 9])
    log(80, stage="3-7")
    assert [r.size for r in build(log.rows, zh, table, 120.0)[0].rounds] == [8, 9, 9]
    hidden = [r for r in log.rows if not (r.kind == "units" and r.t > 40)]       # 升级以后一直没看到大字
    assert [r.size for r in build(hidden, zh, table, 120.0)[0].rounds] == [8, 9, 9]


def test_the_portal_does_not_change_how_many_are_on_board(zh, table):
    """要打起来时传送门的光盖住了第一个数字，8/8 读成 2/8：取这回合里最大的。升级以后重新数。"""
    log = Log(zh, table)(0, stage="4-2", bar=True, level=8)(3, units=[7, 8])(9, units=[8, 8])(30, units=[2, 8])
    log(60, stage="4-3")(62, units=[8, 8])(70, level=9, units=[8, 9])(75, units=[9, 9])(90, units=[1, 9])
    assert [r.size for r in build(log.rows, zh, table, 120.0)[0].rounds] == [8, 9]


def test_one_too_many_while_swapping(zh, table):
    """换人时先多放一个上去，写成红的“7/6”：开打时最多还是 6 个。"""
    log = Log(zh, table)(0, stage="3-5", bar=True, level=6)(3, units=[6, 6])(20, units=[7, 6])(21, units=[6, 6])(40, stage="3-6")(42, units=[7, 6])
    assert [r.size for r in build(log.rows, zh, table, 80.0)[0].rounds] == [6, 6]


def test_two_of_the_same_are_not_someone_missing(zh, table):
    """场上有两个同名的：人数比不同的英雄多，可是伤害统计里每一行都认得出谁，不是没看到。"""
    board = "Jhin Mel Galio Nasus Lucian"
    log = Log(zh, table)(0, stage="3-5", bar=True, level=6).board(5, board)(6, units=[6, 6]).team(38, board + " Nasus")
    log(40, stage="3-6").board(45, board)(46, units=[6, 6]).team(78, "Jhin Mel Galio Nasus")
    first, second = build(log.rows, zh, table, 80.0)[0].rounds
    assert set(first.board.units) == set(units(board)) == set(second.board.units) and (first.size, second.size) == (6, 6)
    assert first.unseen == 0 and second.unseen == 1                       # 第二回合还差两行没看到，说不准


def test_damage_numbers_opened_while_planning_are_from_the_last_fight():
    """备战、选秀时自己点开伤害统计，看到的是上一次打的；前面是选秀，就再往前一回合。"""
    timeline = [Span(0, 60, "3-2"), Span(60, 120, "3-3"), Span(120, 150, "3-4"), Span(150, 210, "3-5"), Span(210, 230, "3-6")]
    log = Log()
    for t in (3, 55, 62, 74, 115, 146, 152, 170, 205, 215, 228):
        log(t, team=[[unit("Jhin"), 1]])
    assert [[r.t for r in found] for found in teams(log.rows, timeline)] == [[55, 62, 74], [115, 146, 152, 170], [], [205, 215], [228]]


def test_faces_in_the_damage_numbers_are_on_the_board(zh, table):
    """打完时的伤害统计偶尔拖到下一回合开头：算上一回合的。塔里克和扎克羁绊一样，看到谁就是谁。"""
    first, later = "Nasus Mel Thresh Jhin Galio KSante Zac", "Nasus Mel Thresh Jhin Galio KSante Taric"
    log = Log(zh, table)(0, stage="4-2", bar=True, level=7).board(5, first).team(38, "Jhin Thresh Mel ? Nasus")
    log(40, stage="4-3").team(41, "Jhin Thresh Mel Zac Galio Nasus").board(50, later).team(78, "Taric")
    log(80, stage="4-5").board(85, later)
    (game,) = build(log.rows, zh, table, 120.0)
    boards = [r.board for r in game.rounds]
    assert [set(b.seen) for b in boards] == [set(units("Nasus Mel Thresh Jhin Galio Zac")), {unit("Taric")}, set()]
    assert set(boards[0].units) == set(units(first)) and set(boards[1].units) == set(units(later))
    assert game.rounds[1].entered == units("Taric") and game.rounds[1].left == units("Zac")
    assert tuple(game.rounds[0].fought) == units("Jhin Thresh Mel Zac Galio Nasus")          # 顺序照看得最全的那一份
    row = to_dict(game, zh)["rounds"][1]
    assert row["agrees"] is True and [u["name"] for u in row["board"] if u["seen"]] == [zh.name(unit("Taric"))]
    assert "伤害最高</span>烬、锤石、梅尔</span>" in render(game, zh, title="t")


def test_nothing_changes_on_board_during_the_carousel(zh, table):
    """选秀不打：那回合不推棋盘。这时买的、升的级，都算到后面那回合换的人里。"""
    log = Log(zh, table)(0, stage="4-3", bar=True, level=6).shop(1, "Ashe Olaf Sett Kennen Mel", 50).board(5, "Nasus Mel Thresh Jhin Galio KSante")
    log.team(38, "Jhin Thresh Mel Galio Nasus KSante")(40, stage="4-4", level=7).shop(45, "Ashe Olaf Sett Kennen Zac", 40)
    log.shop(60, "Ashe Olaf Sett Kennen -", 36).team(68, "Jhin Thresh")                          # 选秀时又点开来看了一眼
    log(70, stage="4-5").board(75, "Nasus Mel Thresh Jhin Galio KSante Zac").team(108, "Jhin Thresh Mel Galio Nasus KSante Zac")
    (game,) = build(log.rows, zh, table, 120.0)
    before, carousel, after = game.rounds
    assert (carousel.stage, carousel.board, carousel.fought, carousel.turn) == ("4-4", None, {}, False)
    assert [e.unit for e in carousel.bought] == [unit("Zac")] and len(before.fought) == 6
    assert after.entered == (unit("Zac"),) and after.left == () and after.board.agrees
    said, page = text(game, zh), render(game, zh, title="t")
    assert "没看清" not in said and "选秀" in said.splitlines()[1] and "没看清羁绊栏" not in page
    assert "选秀，不打" in page and "要打的 2 回合里 2 回合推出了棋盘" in page


def test_a_team_of_someone_else_is_not_mine(zh, table):
    """打完了去看别人的棋盘，伤害统计里就是别人的英雄：他们的羁绊不在自己的羁绊栏里，不算。"""
    board, other = "Olaf Taric Nasus Sett Kennen Annie", "Jhin3 Mel2 Galio Ashe Zeri"
    log = Log(zh, table)(0, stage="3-1", bar=True, level=6).team(37, other)
    log(40, stage="3-2").board(45, board).team(77, "Olaf2 Annie ? Nasus Sett").team(79, other)
    log(80, stage="3-3").board(85, board).team(117, other)(120, stage="3-5").board(125, board).team(157, "Olaf Taric Nasus Sett Kennen Jhin")
    (game,) = build(log.rows, zh, table, 160.0)
    blind, first, second, third = game.rounds
    assert set(blind.fought) == set(units("Jhin Mel Galio Ashe Zeri"))               # 还没看到过羁绊栏，说不准是谁的：留着
    assert first.fought == {unit("Olaf"): 2, **dict.fromkeys(units("Annie Nasus Sett"), 1)} and second.fought == {}
    assert first.board.units == second.board.units and first.board.agrees and second.board.agrees and not second.turn
    assert unit("Jhin") in third.fought and not third.board.agrees                    # 多半是自己的，只有一个对不上：留着，标出来


def test_a_team_seen_while_looking_away_has_to_fit_better(zh, table):
    """看不见自己的底栏时看到的伤害统计，多半是别人的：碰巧有一半羁绊对得上的不算，七成以上的才算。选装备时也看不见底栏，自己的照样算。"""
    board, other = "Smeech Mel Yorick Galio Swain Olaf", "Vi Yorick Rell Taric"

    def fought(names: str, **how) -> set[str]:
        log = Log(zh, table)(0, stage="6-5", bar=True, level=6).board(5, board)(36, **how).team(37, names)
        return set(build(log.rows, zh, table, 60.0)[0].rounds[-1].fought)

    assert fought(other, bar=True) == set(units(other)) and fought(other, bar=False) == set()
    assert fought(board, bar=False) == fought(board, bar=False, choice={"kind": "item", "cards": []}) == set(units(board))


def test_the_second_page_of_traits_is_not_the_board(zh, table):
    """羁绊多于 9 个时可以翻到第二页，只剩最后几行：不拿来推棋盘，也不拿来判断伤害统计是谁的。"""
    board = "Jhin Mel Galio Nasus Lucian Olaf Taric Zac Annie"
    first, second = (trait_panel(units(board), zh, table, page=page) for page in (1, 2))
    assert first.hidden and 0 < len(second.rows) <= 9 and not {r.trait for r in first.rows} & {r.trait for r in second.rows}
    turned = {"rows": [[r.trait, r.count, r.active] for r in second.rows], "hidden": 0, "missing": 0}
    log = Log(zh, table)(0, stage="5-1", bar=True, level=9).board(5, board).team(37, board)
    log(40, stage="5-2", units=[9, 9])(45, traits=turned).team(77, board)                                   # 翻了一整回合，看到了伤害统计
    log(80, stage="5-3", units=[9, 9])                                                                      # 又一回合，没看到
    log(120, stage="5-5", units=[9, 9]).board(150, board)(156, traits=turned)(160, stage="5-6", units=[9, 9])
    (game,) = build(log.rows, zh, table, 200.0)
    assert [set(r.board.units) if r.board else None for r in game.rounds] == [set(units(board))] * 2 + [None, set(units(board)), None]
    assert set(game.rounds[1].fought) == set(units(board)) and not any(r.turn or r.entered for r in game.rounds)
    few = {"rows": [[r.trait, r.count, r.active] for r in trait_panel(units("Olaf"), zh, table).rows], "hidden": 0, "missing": 0}
    (early,) = build(Log(zh, table)(0, stage="1-2", bar=True, level=3, units=[1, 3], traits=few)(20, stage="1-3").rows, zh, table, 40.0)
    assert early.rounds[0].board.units == units("Olaf")                                                     # 人少的时候本来就没几行


def test_a_chat_box_over_the_bottom_of_the_traits(zh, table):
    """主播把聊天叠在左下角：满 9 行的看到过好多种，“还有几个”却从来读不到，或者读到聊天里的数，都当成不知道；读到过的录像里，没写就是没有。"""
    names, kinds_seen = [n for u in sorted(table.units) if (n := u[3:-2]) and unit(n) == u and len(table.units[u]) > 1], {}
    for step in (1, 3, 5):                                                                                  # 挑 9 行各不一样的几套
        for k in range(len(names)):
            board = " ".join(dict.fromkeys(names[(k + step * i) % len(names)] for i in range(9)))
            panel = trait_panel(units(board), zh, table)
            if panel.hidden:
                kinds_seen.setdefault(frozenset(r.trait for r in panel.rows), board)
    boards, stages = list(kinds_seen.values())[:7], ("4-1", "4-2", "4-3", "4-5", "4-6", "4-7", "5-1")
    assert len(boards) == 7

    def game(bottom):
        log = Log(zh, table)
        for k, board in enumerate(boards):
            panel = trait_panel(units(board), zh, table)
            traits = {"rows": [[r.trait, r.count, r.active] for r in panel.rows], "hidden": bottom(k, panel.hidden), "missing": 0}
            log(40 * k, stage=stages[k], bar=True, level=9, units=[9, 9], traits=traits).team(40 * k + 37, board)
        return build(log.rows, zh, table, 280.0)[0]

    chat = game(lambda k, n: 97 if k == 5 else 0)
    assert all(r.panel.covered and not r.panel.hidden for r in chat.rounds)
    assert [set(r.board.units) for r in chat.rounds] == [set(units(b)) for b in boards] and all(r.board.agrees for r in chat.rounds)
    clear = game(lambda k, n: 0 if k == 3 else 97 if k == 5 else n)
    assert [r.panel.covered for r in clear.rounds] == [k == 5 for k in range(7)] and [bool(r.panel.hidden) for r in clear.rounds] == [k not in (3, 5) for k in range(7)]


def test_a_golden_row_read_as_grey(zh, table):
    """亮着的总排在灰的上面：灰的下面还有亮的，就是最高档的金色看成了灰的，数字也没读准；混进灰的里面一行亮的，是那一行看错了。"""
    board = "Thresh Jhin Mel Galio KSante Nasus"
    rows = [[r.trait, r.count, r.active] for r in trait_panel(units(board), zh, table).rows]
    lit = sum(active for *_, active in rows)
    assert 2 <= lit <= len(rows) - 3

    def panel(k, count, active, hidden=0, covered=False):
        wrong = [list(row) for row in rows]
        wrong[k][1:] = count, active
        return _panel({"rows": wrong, "hidden": hidden, "missing": 0}, covered)

    top = panel(0, 1, False)
    assert (top.rows[0].active, top.rows[0].count) == (True, None) and [r.active for r in top.rows] == [k < lit for k in range(len(rows))]
    low = panel(len(rows) - 1, 5, True)
    assert (low.rows[-1].active, low.rows[-1].count) == (False, None) and low.rows[:-1] == tuple(TraitCount(*row) for row in rows[:-1])
    nine = {"rows": [*rows, *([f"T{k}", 1, False] for k in range(9 - len(rows)))][:9], "hidden": 0, "missing": 0}
    assert _panel(nine, True).rows[-1].count is None and _panel(nine, True).covered and _panel(nine, False).rows[-1].count == 1      # 聊天也盖住第 9 行一半


def test_a_trait_with_its_own_row_in_the_damage_stats(zh, table):
    """伤害统计 7 行、场上 6 个人：没认出来的那一行是羁绊自己打的伤害，不是还有一个没看到的英雄。"""
    board = "Thresh Jhin Mel Galio KSante Nasus"
    log = Log(zh, table)(0, stage="4-1", bar=True, level=6).board(5, board).team(37, "Thresh Jhin ? Mel Galio KSante Nasus")
    (game,) = build(log(40, stage="4-2").rows, zh, table, 60.0)
    assert set(game.rounds[0].board.units) == set(units(board)) and game.rounds[0].board.agrees
    assert _spare([r for r in log.rows if r.kind == "team"], 6) == 0 and _spare([r for r in log.rows if r.kind == "team"], 8) == 2


def test_nobody_is_added_when_everyone_was_seen(zh, table):
    """伤害统计里的人数和场上人数一样多，羁绊栏里多出来的只能是纹章、海克斯给的，不再推出一个没上场的英雄。"""
    board, extra = "Olaf Taric Nasus Sett Kennen Annie", tuple(table.units[unit("Ashe")])       # 正好是艾希的两个羁绊
    log = Log(zh, table)
    for k, stage in enumerate(("3-1", "3-2", "3-3", "3-5", "3-6")):
        log(40 * k, stage=stage, bar=True, level=6).board(40 * k + 5, board, emblems=extra)
        if stage != "3-5":                                                                       # 这回合没看到伤害统计
            log.team(40 * k + 37, board)
    (game,) = build(log.rows, zh, table, 200.0)
    assert [set(r.board.units) for r in game.rounds] == [set(units(board))] * 5
    assert all(r.board.agrees and set(r.board.emblems) == set(extra) and not r.entered for r in game.rounds)
    twice = Log(zh, table)(0, stage="3-1", bar=True, level=7).shop(1, "Ashe Galio Mel Jhin -", 40).shop(2, "- Galio Mel Jhin -", 38)
    twice.board(5, board)(6, units=[7, 7]).team(37, board + " Olaf")                              # 带了两个奥拉夫，少的那个不是艾希
    (game,) = build(twice.rows, zh, table, 60.0)
    assert set(game.rounds[0].board.units) == set(units(board)) and _spare(twice.rows[-1:], 7) == 0


def test_stars_are_read_when_seen_and_guessed_otherwise(zh, table):
    """打的时候看到几星就是几星；没看到的回合，按以前看到的和买过几张估，取大的。"""
    log = Log(zh, table)(0, stage="3-1", bar=True, level=5).shop(1, "Nasus Nasus Nasus Olaf Sett", 40).board(3, "Olaf Taric Nasus Sett Kennen")
    for k in range(3):
        log.shop(4 + k, " ".join(["-"] * (k + 1) + ["Nasus"] * (2 - k) + ["Olaf", "Sett"]), 38 - 2 * k)
    log(40, stage="3-2").board(45, "Olaf Taric Nasus Sett Kennen")(46, units=[6, 6]).team(75, "Nasus2 Taric2 Olaf Olaf2 Sett")
    log(80, stage="3-3").board(85, "Olaf Taric Nasus Sett Kennen")
    (game,) = build(log.rows, zh, table, 120.0)
    nasus, taric, olaf, sett = units("Nasus Taric Olaf Sett")
    first, second, third = (r.stars for r in game.rounds)
    assert first[nasus] == 2 and first[taric] == 1                       # 买过三张；没买过也没看到
    assert second == {nasus: 2, taric: 2, olaf: 2, sett: 1, unit("Kennen"): 1}       # 带了两个奥拉夫，记星级高的
    assert third[taric] == 2 and [r.fought for r in game.rounds] == [{}, {nasus: 2, taric: 2, olaf: 2, sett: 1}, {}]
    page = render(game, zh, title="t")
    assert "内瑟斯，约 2 星" in page and "内瑟斯，2 星" in page


def test_the_star_level_seen_last_counts(zh, table):
    """伤害统计刚弹出来那一下，一星会看成两星：照后看到的。上了两个同名的，照两个都看得到的那份。"""
    log = Log(zh, table)(0, stage="3-2", bar=True, level=4).board(5, "Olaf Taric Nasus Varus")
    log.team(36, "Varus2 Nasus2 Olaf").team(37.6, "Varus Nasus2 Olaf Olaf2").team(39.2, "Varus ? Olaf")(40, stage="3-3")
    (game,) = build(log.rows, zh, table, 60.0)
    varus, nasus, olaf = units("Varus Nasus Olaf")
    assert game.rounds[0].fought == {varus: 1, nasus: 2, olaf: 2} and list(game.rounds[0].fought) == [varus, nasus, olaf]


def test_the_last_page_says_who_wears_what(zh, table):
    log = Log(zh, table)(0, stage="5-1", bar=True, level=6).board(5, "Thresh Jhin Mel Galio KSante Nasus")(60, bar=False)
    log(70, result={"place": 3, "units": ["DA_Jhin19", "", "DA_Thresh19"], "stars": [2, 1, 1], "more": 0,
                    "items": [["DA_InfinityEdge", "DA_LastWhisper"], ["DA_Deathblade"], []]})
    log(74, result={"place": 3, "units": ["DA_Jhin19", "", "DA_Thresh19"], "stars": [1, 1, 1], "more": 0, "items": [[], [], []]})     # 正在淡出
    (game,) = build(log.rows, zh, table, 90.0)
    jhin, thresh = units("Jhin Thresh")
    assert game.final == (jhin, thresh) and game.final_board == ((jhin, 2, ("DA_InfinityEdge", "DA_LastWhisper")), (thresh, 1, ()))
    assert game.final_items == ("DA_InfinityEdge", "DA_LastWhisper", "DA_Deathblade")        # 没认出头像的那个带着的也算
    assert to_dict(game, zh)["final"][0]["items"][0]["name"] == "无尽之刃"
    page = render(game, zh, title="t")
    assert "最后的棋盘" in page and 'title="烬，2 星"' in page and "无尽之刃" in page


def test_faces_that_contradict_the_traits_are_pointed_out(zh, table):
    log = Log(zh, table)(0, stage="4-2", bar=True, level=4).board(5, "Olaf Taric Nasus Sett")
    log.team(38, "Olaf Jhin")(40, stage="4-3").board(45, "Olaf Taric Nasus Sett")
    (game,) = build(log.rows, zh, table, 80.0)
    assert not game.rounds[0].board.agrees and game.rounds[1].board.agrees
    assert unit("Jhin") in game.rounds[0].board.units
    assert text(game, zh).count("伤害统计和羁绊栏对不上") == 1 and render(game, zh, title="t").count("伤害统计里看到的英雄和羁绊栏对不上") == 1


def test_more_faces_than_the_level_allows(zh, table):
    """没看到“9/9”、也不知道人口多了一个：看到几个头像，场上就至少有几个。"""
    board = "Thresh Jhin Mel Galio KSante Nasus Lucian Olaf"
    log = Log(zh, table)(0, stage="4-2", bar=True, level=7).board(5, board).team(38, board)(40, stage="4-3")
    rows = [r for r in log.rows if r.kind != "units"]
    (game,) = build(rows, zh, table, 80.0)
    assert [r.size for r in game.rounds] == [8, 7] and set(game.rounds[0].board.units) == set(units(board))


def test_items_picked_up_and_put_back_did_not_move(zh):
    """拖起来看了看又放回去：不算用掉又得到。放回去得太久，就当成真的动过。"""
    log = Log()(0, items=bench("BFSword ChainVest NegatronCloak"))(10, items=bench("ChainVest NegatronCloak"))
    log(11, items=bench("NegatronCloak"))(13, items=bench("BFSword ChainVest NegatronCloak"))(30, items=bench("BFSword NegatronCloak"))
    log(40, items=bench("BFSword ChainVest NegatronCloak"))
    events = item_events(log.rows, zh, 60)
    assert [(e.t, e.kind, e.item) for e in events if e.t > 0] == [(30, "use", item("ChainVest")), (40, "gain", item("ChainVest"))]


def _moves(log: Log, zh, end: float = 60.0) -> list[tuple[float, str, str]]:
    return [(e.t, e.kind, e.item) for e in item_events(log.rows, zh, end) if e.t > 0]


def test_a_cursor_on_an_empty_slot_is_not_an_item(zh):
    """鼠标压着空格子时会有一眼像某件装备（没把握，前面带问号）：前后连着看到两秒才算。真的被压着，前后都看得清，也算。"""
    sword, vest, cloak = bench("BFSword ChainVest NegatronCloak")
    log = Log()(0, items=[sword, vest])(10, items=[sword, vest, "?DA_Deathblade"])(10.6, items=[sword, vest])
    log(20, items=[sword, "?" + vest])(24, items=[sword, vest])                                 # 鼠标停在锁子甲上
    log(30, items=[vest, "?DA_Deathblade"])(30.6, items=[vest, cloak])                          # 拖走大剑的同时来了斗篷
    assert _moves(log, zh) == [(30, "use", sword), (30.6, "gain", cloak)]
    log(40, items=[vest, cloak, "?" + vest])(41, items=[vest, cloak])                           # 本来就有一件，多出来的那件没把握
    assert len(_moves(log, zh)) == 2


def test_a_new_item_beside_a_covered_slot_still_counts(zh):
    """旁边有一格没认出来的那一眼里，看清楚的新装备照样算；少了的可能是被挡着，不算用掉。"""
    sword, vest, cloak = bench("BFSword ChainVest NegatronCloak")
    log = Log()(0, items=[sword, vest])(10, items=[sword, "", cloak])(10.6, items=[sword, vest])(20, items=[sword, "?DA_Deathblade"])
    log(20.6, items=[sword, vest])
    assert _moves(log, zh) == [(10, "gain", cloak), (10.6, "use", cloak)]


def test_an_icon_that_never_looks_certain_still_counts(zh):
    """装备拆卸器和金制的太像，一直没把握：连着看到两秒就算，中间装备栏里来了别的也不打断。"""
    tool, (sword,) = "DA_Consumable_ItemRemover", bench("BFSword")
    log = Log()(0, items=[])(10, items=["?" + tool])(11, items=["?" + tool, sword])(12.5, items=["?" + tool])(30, items=[])
    assert _moves(log, zh) == [(10, "gain", tool), (11, "gain", sword), (12.5, "use", sword), (30, "use", tool)]


def test_an_item_used_the_moment_it_arrives(zh):
    """拿到不到一秒就给了英雄：看得清的一眼就算。"""
    sword, vest = bench("BFSword ChainVest")
    log = Log()(0, items=[sword])(10, items=[sword, vest])(10.6, items=[sword])(20, items=[sword, "DA_LastWhisper"])(21.2, items=[sword, vest])
    assert _moves(log, zh) == [(10, "gain", vest), (10.6, "use", vest), (20, "gain", "DA_LastWhisper"),
                               (21.2, "use", "DA_LastWhisper"), (21.2, "gain", vest)]


def test_the_last_look_before_the_bar_disappears_does_not_last(zh):
    """选海克斯、选秀时看不到装备栏：走开前那一眼没看清的，不能因为隔了很久才再看到就当真。"""
    sword, vest = bench("BFSword ChainVest")
    log = Log()(0, bar=True, items=[sword, vest])(20, items=[sword, vest, "?DA_Deathblade"])(20.4, bar=False)(50, bar=True, items=[sword, vest])
    log(60, items=[sword, ""])(60.3, bar=False)(90, bar=True, items=[sword, vest])
    assert _moves(log, zh, 120) == []


def test_parts_covered_for_a_while_leave_in_their_own_order(zh):
    """有一格看不清的那几秒里，散件一件件拖走了，看清楚了才一起算：先后照原来的读数。刚被挡住的那两件，说不准是不是一起没的。"""
    parts = "BFSword SparringGloves TearOfTheGoddess NegatronCloak"
    sword, gloves, tear, cloak = bench(parts)
    log = Log()(0, items=[sword, gloves, tear, cloak])(20, items=["", gloves, tear, cloak])(21, items=["", tear, cloak])(23, items=["", cloak])(24, items=[""])
    log(25, items=[])
    assert _moves(log, zh) == [(20, "use", sword), (21, "use", gloves), (23, "use", tear), (24, "use", cloak)]
    log = Log()(0, items=[sword, gloves, tear, cloak])(20, items=["", "", tear, cloak])(22, items=["", "", tear])(25, items=[tear])
    assert _moves(log, zh) == [(20, "use", sword), (20, "use", gloves), (22, "use", cloak)]
    log = Log()(0, items=[sword, gloves, tear, cloak])(20, items=[tear, cloak])(30, items=[])        # 看得清楚、同一眼里没了：合成了
    assert _moves(log, zh) == [(20, "craft", "DA_InfinityEdge"), (30, "craft", "DA_AdaptiveHelm")]


def test_a_dragged_item_is_not_two(zh):
    """拖着大剑经过装备栏，认出两把，放下就没了：没有多一把。停得久的是真的又来了一把。"""
    sword, vest = bench("BFSword ChainVest")
    log = Log()(0, items=[sword, vest])(10, items=[sword, vest, sword])(11, items=[vest])
    assert _moves(log, zh) == [(11, "use", sword)]
    log = Log()(0, items=[sword, vest])(10, items=[sword, vest, sword])(13, items=[sword, vest])
    assert _moves(log, zh) == [(10, "gain", sword), (13, "use", sword)]


def test_items_that_change_by_themselves_were_not_used(zh, table):
    """潘朵拉的装备：每回合一开始，装备栏里的随机变成别的。一件换一件，不是用掉了又得到；没拿这个海克斯的，照平常的算。"""
    def moves(picked: str) -> list[list[tuple[str, str, tuple[str, ...]]]]:
        log = Log(zh, table)(0, stage="2-1", bar=True)(5, choice={"kind": "augment", "cards": [picked, "DA_ClearMind", "DA_TheTraitTree"]})
        log(12, choice=None)(14, augments=[[picked]])(20, items=bench("BFSword SparringGloves InfinityEdge"))
        log(60, stage="2-2")(61, items=[])(62, items=bench("ChainVest Deathblade NegatronCloak"))(100, stage="2-3")
        (game,) = build(log.rows, zh, table, 140.0)
        return [[(e.kind, e.item, e.parts) for e in r.items] for r in game.rounds]

    vest, cloak, sword, gloves = bench("ChainVest NegatronCloak BFSword SparringGloves")
    first, second, third = moves("DA_PandorasItemsI")
    assert [kind for kind, *_ in first] == ["gain"] * 3 and third == []
    assert sorted(second) == sorted([("turn", vest, (sword,)), ("turn", cloak, (gloves,)), ("turn", "DA_Deathblade", ("DA_InfinityEdge",))])
    assert "craft" in [kind for kind, *_ in moves("DA_CalculatedLoss")[1]]


def test_an_item_crafted_on_the_bench_stays_there(zh):
    log = Log()(0, items=bench("BFSword SparringGloves"))(10, items=["DA_InfinityEdge"])(20, items=[])
    found = item_events(log.rows, zh, 60)[2:]
    assert [(e.kind, e.item, e.kept) for e in found] == [("craft", "DA_InfinityEdge", True), ("use", "DA_InfinityEdge", False)]


def test_result_is_plain_json_with_names(game, zh):
    data = json.loads(json.dumps(to_dict(game, zh), ensure_ascii=False))
    third = data["rounds"][2]
    assert {u["name"] for u in third["board"]} == {"锤石", "梅尔", "烬", "加里奥", "奎桑提", "内瑟斯"}
    assert third["comp"] == {"id": "431004", "name": "古典乐 锤石", "hits": 6} and third["turn"] is True
    assert data["picks"][0]["picked"]["name"] == zh.name("DA_ClearMind")
    assert data["rounds"][1]["bought"][0]["guessed"] is True


def test_page_shows_the_story_and_escapes_text(game, zh):
    page = render(game, zh, title="<我的> 录像 & 1")
    assert "&lt;我的&gt; 录像 &amp; 1" in page and "<我的>" not in page
    assert "大变阵" in page and "古典乐 锤石" in page and "海克斯三选一" in page and "换掉" in page and "选了" in page
    assert page.count("<figure") == 4 and "http" not in page.replace("http-equiv", "")
    lines = text(game, zh).splitlines()
    assert len(lines) == 4 and "大变阵" in lines[2] and "选了" in lines[3]


def test_page_embeds_each_icon_once(game, zh):
    from io import BytesIO

    from PIL import Image

    data = BytesIO()
    Image.new("RGBA", (8, 8), (200, 0, 0, 255)).save(data, "PNG")
    page = render(game, zh, title="x", icon=lambda kind, ident: data.getvalue())
    shown = {u for r in game.rounds for u in (*r.board.units, *r.left)}
    assert page.count("background-image") >= len(shown)
    assert page.count('class="icon champions') > len(shown)       # 出现很多次，图只放一份
    with Image.open(BytesIO(tinted(data.getvalue(), (10, 20, 30)))) as image:
        assert image.convert("RGBA").getpixel((0, 0)) == (10, 20, 30, 200)
    assert tinted(b"not a png", (0, 0, 0)) == b"not a png"


def test_trait_numbers_that_flicker_are_put_together(zh, table):
    """羁绊栏里有的数字一会儿读得出、一会儿读不出：合成一份齐全的。真换了人才算另一份。"""

    def value(names: str, unread: int | None = None) -> dict:
        panel = trait_panel(units(names), zh, table)
        rows = [[r.trait, None if i == unread else r.count, r.active] for i, r in enumerate(panel.rows)]
        return {"rows": rows, "hidden": panel.hidden, "missing": 0}

    before, after = "Olaf Taric Nasus Sett", "Olaf Taric Nasus Galio"
    found = [Span(0, 10, value(before))]
    found += [Span(t, t + 2, value(after, unread=t // 2 % 2)) for t in range(10, 30, 2)]
    (late, share), = _panels(found, 0, 30, 4, table)
    assert late == trait_panel(units(after), zh, table) and share > 0.9

    found = [Span(0, 20, value(before)), Span(20, 30, value(after))]
    assert [panel for panel, _ in _panels(found, 0, 30, 4, table)] == [trait_panel(units(n), zh, table) for n in (after, before)]


def test_bottom_rows_missed_for_a_while(zh, table):
    """羁绊栏最底下没亮的几行，有时候整行没认出来，看着就像没有：前后看到过全的，照全的算。真的换了人不补。"""
    def value(names: str, cut: int = 0) -> dict:
        panel = trait_panel(units(names), zh, table)
        return {"rows": [[r.trait, r.count, r.active] for r in panel.rows][:len(panel.rows) - cut], "hidden": panel.hidden, "missing": 0}

    whole, short, other = value("Olaf Taric Nasus Sett"), value("Olaf Taric Nasus Sett", 2), value("Olaf Taric Nasus Galio", 2)
    crew = [Span(0, 100, [4, 4])]
    assert _full_height([Span(0, 10, whole), Span(10, 15, short), Span(15, 30, whole)], crew) == [Span(0, 30, whole)]
    assert _full_height([Span(0, 10, whole), Span(10, 30, short)], crew) == [Span(0, 30, whole)]
    for found, size in (([Span(0, 10, whole), Span(10, 30, other)], crew), ([Span(0, 10, whole), Span(10, 30, short)], [Span(0, 10, [4, 4]), Span(10, 99, [3, 4])]),
                        ([Span(0, 10, whole), Span(10, 40, value("Lux")), Span(40, 60, short)], crew)):
        assert _full_height(found, size) == found
    # 上一回合人数不一样没关系，看挨着的那一头：第 6 秒上到四个人，第 10 秒起栏底少了两行，还是这四个人
    grown = [Span(0, 6, [3, 4]), Span(6, 100, [4, 4])]
    assert _full_height([Span(0, 10, whole), Span(10, 30, short)], grown) == [Span(0, 30, whole)]
    assert _full_height([Span(0, 10, short), Span(10, 30, whole)], [Span(0, 100, [4, 4])]) == [Span(0, 30, whole)]


def test_a_panel_without_numbers_is_not_used(zh, table):
    """亮着的几个羁绊都没读出是几个人（整栏挪了位置），什么阵容都对得上：不用它，还是上一个棋盘。"""
    log = Log(zh, table)(0, stage="2-1", bar=True).board(1, "Olaf Taric Nasus Mel")(40, stage="2-2")
    blind = [[r.trait, None, True] for r in trait_panel(units("Olaf Taric Nasus Mel"), zh, table).rows]
    log(41, traits={"rows": blind, "hidden": 0, "missing": 0})(80, stage="2-3").board(85, "Olaf Taric Nasus")
    (only,) = build(log.rows, zh, table, 120.0)
    assert [r.board is None for r in only.rounds] == [False, True, False]


def test_unreadable_rounds_are_kept_but_marked(zh, table):
    log = Log(zh, table)(0, stage="2-1", bar=True)(40, stage="2-2")
    log.board(41, "Olaf Taric", missing=3)(80, stage="2-3").board(81, "Olaf Taric")
    (only,) = build(log.rows, zh, table, 120.0)
    assert [r.board is None for r in only.rounds] == [True, True, False]
    assert "没看清" in text(only, zh) and "这回合没看清羁绊栏" in render(only, zh, title="x")


def test_nothing_recognised_gives_no_games(zh, table):
    assert build([], zh, table, 10.0) == []


def test_small_helpers(zh):
    assert [clock(x) for x in (0, 65, 3725)] == ["0:00", "1:05", "1:02:05"]
    assert [star_guess(n) for n in (1, 2, 3, 8, 9)] == [1, 1, 2, 2, 3]
    assert likely_comp(units("Olaf Taric"), zh) == ("", 0)        # 人太少，说像谁都是瞎猜
    assert likely_comp(units("Ashe Annie Lulu Taric Zac Yorick"), zh)[0] == "431000"
    assert AugmentPick("augment", 0, 1, (("a", "b"), ("c",))).last == ("b", "c")
