"""开发版的实时建议：只看到现在为止手里有什么（vod/now.py）、首选怎么换（dev/coach.py）、什么时候提醒什么（dev/tips.py），
和拿录像考它的工具（vod/asif.py）。读数是编的，不看画面。"""

from __future__ import annotations

import json
import math
from collections import Counter
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import pytest

from test_vod_digest import played
from test_vod_game import Log, bench
from tft_fake import ASHE, DRAVEN, QIYANA, THRESH, details, planner, snap  # noqa: F401
from tft_helper.dev import tips as T
from tft_helper.dev.coach import Coach, Seen, because
from tft_helper.dev.follow import OPEN, follow, in_time, lines
from tft_helper.dev.journal import Journal
from tft_helper.dev.lineup import Find, Stand
from tft_helper.dev.routes import Hand, Planner
from tft_helper.vod import asif
from tft_helper.vod.board import BoardGuess
from tft_helper.vod.game import Round, build, position
from tft_helper.vod.now import Now, now, this_game
from tft_helper.vod.reader import Reading
from tft_helper.vod.stock import stocks
from tft_helper.vod.store import load_readings
from vod_fake import item, table, unit, units, zh  # noqa: F401

EDGE = "DA_InfinityEdge"


# ---- 只看到现在为止 --------------------------------------------------------------


def test_what_comes_later_does_not_matter(zh, table):  # noqa: F811
    """同一个时刻，给不给后来的读数，看到的都一样。"""
    rows, end = played(zh, table)
    for t in (12.0, 55.0, 170.0, 300.0, 420.0):
        early, late = (now([r for r in rows if r.t <= until], zh, table, t) for until in (t, end))
        assert early == late and early.stage == max((r.value for r in rows if r.kind == "stage" and r.t <= t), key=position)


def test_the_hand_is_the_same_as_in_the_whole_game(zh, table):  # noqa: F811
    """一回合快打完时看到的手里有什么，和看完整局再算的下一回合开始时一样。"""
    rows, end = played(zh, table)
    game = build(rows, zh, table, end)[0]
    held = stocks(game, zh)
    for k in (0, 3, 7):
        seen = now(rows, zh, table, game.rounds[k].t1 - 0.5)
        assert (seen.stock.copies, Counter(seen.stock.parts), Counter(seen.stock.built)) == (held[k + 1].copies, Counter(held[k + 1].parts), Counter(held[k + 1].built))
        assert set(seen.board) == set(game.rounds[k].board.units) == seen.hand.on


def test_before_the_first_round_and_after_the_last(zh, table):  # noqa: F811
    rows, end = played(zh, table)
    assert now([], zh, table, 5.0) is None and now(rows, zh, table, 2.0) is None         # 回合号要看够几秒才算数
    over = now(rows, zh, table, end)
    assert over.over and not now(rows, zh, table, end - 5).over


def test_a_misread_health_does_not_end_the_game_being_played(zh, table):  # noqa: F811
    """选海克斯、选秀时血量常常认成 0 以下。看完整局时后面会看见购买框回来，现在还没有后面：写着第几名才算打完。"""
    log = Log(zh, table)(0, stage="4-2", bar=True, level=7, health=[30, 2]).shop(1, "Olaf Taric - - -", 10)
    log(20, bar=False)(21, choice={"kind": "augment", "cards": ["DA_ClearMind"]})(23, health=[-3, 2])
    late = now(log.rows, zh, table, 50)
    assert not late.over and late.health == 30
    assert now(log(55, result={"place": 5}).rows, zh, table, 55.5).over


def test_health_does_not_drop_at_a_glance(zh, table):  # noqa: F811
    """名单滑动的时候，自己的血常常认成 1，过几秒又对了：输一次掉不了那么多的，要看很久才信，掉到 1 的一直不信；掉得不多的，多看几秒就算。"""
    log = Log(zh, table)(0, stage="3-2", bar=True, level=6, health=[80, 2])(20, health=[1, 8])(32, health=[80, 2])(40, stage="3-3")
    log(41, health=[71, 3])(45, health=[71, 4])(60, health=[1, 8])(130, health=[40, 6])(240, stage="3-5")
    health = lambda t: now(log.rows, zh, table, t).health  # noqa: E731
    assert [health(t) for t in (21, 31, 33, 41, 43, 44)] == [80, 80, 80, 80, 80, 71]
    assert [health(t) for t in (61, 90, 129, 131, 185, 191)] == [71, 71, 71, 71, 71, 40]
    back = Log(zh, table)(0, stage="3-2", bar=True, level=6, health=[80, 2])(40, stage="3-3")(105, health=[1, 8])(107, health=[80, 2])
    assert [now(back.rows, zh, table, t).health for t in (106, 107.5, 109)] == [80] * 3                          # 刚变回来，1 停得更久，也不算
    low = Log(zh, table)(0, stage="5-2", bar=True, level=8, health=[14, 5])(20, health=[1, 6])
    assert [now(low.rows, zh, table, t).health for t in (30, 36)] == [14, 1]


def test_health_lost_in_this_fight_counts_at_once(zh, table):  # noqa: F811
    """这回合刚打完掉的血，不用等到下一回合：升级、搜牌照现在的血说。那回合记的还是开打以前的，连胜照它算。"""
    log = Log(zh, table)(0, stage="5-1", bar=True, level=8, health=[29, 3])(40, stage="5-2")(75, health=[18, 5])
    before, after = now(log.rows, zh, table, 74), now(log.rows, zh, table, 79)
    assert before.health == 29 and after.health == 18 and after.rounds[-1].health == 29 and after.streak == before.streak


def test_a_digit_missed_is_not_money_spent(zh, table):  # noqa: F811
    """金币忽然少了很多，多半是少认了一位，下一眼就对了：先照原来的算。一两块地花、升级花的马上算，真少了的过一会儿也算。"""
    log = Log(zh, table)(0, bar=True, stage="4-1", level=7, xp=[8, 60], gold=55)(10, gold=5)(10.5, gold=55)(20, gold=53)(30, gold=5)
    log(40, gold=60)(50, gold=12)(50.2, xp=[56, 60])
    gold = lambda t: now(log.rows, zh, table, t).gold  # noqa: E731
    assert [gold(t) for t in (9, 10.2, 11, 20.1)] == [55, 55, 55, 53]
    assert [gold(t) for t in (31, 31.5, 41, 50.5)] == [53, 5, 60, 12] and now(log.rows, zh, table, 31).soon == 31.5


def test_a_streak_is_not_broken_by_a_misread(zh, table):  # noqa: F811
    """血认错了几秒，不能当成刚输了一次：连胜还在。"""
    log = Log(zh, table)(0, stage="2-1", bar=True, level=4, health=[100, 1])(40, stage="2-2")(80, stage="2-3")(118, health=[1, 8])(120, stage="2-5")
    assert now(log.rows, zh, table, 123).streak == 3


def test_units_being_moved_around_are_not_a_new_board(zh, table):  # noqa: F811
    """正在把人拿上拿下的那几秒，场上还算原来那些；摆好了、几秒没再动，才算换了。羁绊栏和人数差一眼变，不会各算各的。"""
    log = Log(zh, table)(0, bar=True, stage="3-1", level=5).board(3, "Draven Braum Olaf Illaoi Taric")
    log.board(20, "Draven Braum Olaf").board(22, "Draven Braum Olaf Illaoi Taric")                      # 拿下来又放回去
    log.board(40, "Draven Braum Olaf Illaoi").board(41.5, "Draven Braum Olaf Illaoi Ashe")              # 换了一个
    board = lambda t: set(now(log.rows, zh, table, t).board)  # noqa: E731
    before, after = set(units("Draven Braum Olaf Illaoi Taric")), set(units("Draven Braum Olaf Illaoi Ashe"))
    assert board(10) == board(21) == board(24) == board(40.5) == board(43) == before and board(45) == after


def test_a_card_just_bought_is_on_the_bench(zh, table):  # noqa: F811
    """羁绊完全一样的两个人，只能靠买牌的时间猜。羁绊栏变过以后才买的，还没上场：场上不会跟着变。"""
    alike = Log(zh, table)(0, bar=True, stage="3-1", level=4, gold=30).shop(1, "Nasus Olaf Taric Sett Zac", 30).board(6, "Olaf Nasus Sett Kennen")
    before = now(alike.rows, zh, table, 15).board
    alike.shop(16, "Nasus Olaf Taric Sett -", 29)
    seen = now(alike.rows, zh, table, 20)
    assert seen.board == before and unit("Zac") not in seen.board and seen.hand.copies[unit("Zac")] == 1


def test_a_card_is_new_for_a_few_seconds(zh, table):  # noqa: F811
    """刚买的几秒里算新来的，以前就有的再买一张不算；到时候会再算一次。"""
    log = Log(zh, table)(0, bar=True, stage="3-1", level=4, gold=30).shop(1, "Nasus Olaf Taric Sett Zac", 30).board(3, "Olaf Sett Kennen Jhin")
    log.shop(5, "- Olaf Taric Sett Zac", 29).shop(20, "Nasus Taric Zoe Annie Zac", 27).shop(21, "Nasus Taric Zoe Annie -", 26).shop(22, "- Taric Zoe Annie -", 25)
    seen = lambda t: now(log.rows, zh, table, t)  # noqa: E731
    assert seen(19).new == frozenset() and seen(21.5).new == seen(23).new == {unit("Zac")} and seen(23).soon == 26
    assert seen(26).new == frozenset() and [seen(26).hand.copies[unit(u)] for u in ("Nasus", "Zac")] == [2, 1]


def test_it_knows_when_to_look_again(zh, table):  # noqa: F811
    """还没看够的，说得出到第几秒就看够了：那时再算一次就行，不用一直算，也不会晚几秒才跟上。"""
    log = Log(zh, table)(0, bar=True, stage="3-1", level=5, health=[80, 2]).board(3, "Draven Braum Olaf Illaoi Taric")
    soon = lambda t: now(log.rows, zh, table, t).soon  # noqa: E731
    assert soon(10) == math.inf
    log.board(20, "Draven Braum Olaf Illaoi")(21, health=[71, 3])
    assert soon(20.5) == 23 and soon(22) == 23 and soon(23) == 23.5 and soon(23.5) == math.inf          # 场上 3 秒，血量 2.5 秒
    log.shop(30, "Ashe Olaf - - -", 20)(31.5, items=["", "?DA_ChainVest"])(40, health=[40, 8])
    assert soon(30.5) == math.inf and soon(33) == 33.5 and soon(34) == math.inf and soon(41) == 100
    log.shop(130, "- Olaf - - -", 19)
    assert soon(131) == 135 and soon(135) == math.inf                                                   # 刚买的那张留不留


def test_the_winner_is_seen_by_the_shop_being_gone(zh, table):  # noqa: F811
    """前两名打完常常没有“第几名”的大字：看着画面的人说自己的购买框很久没出现了，才算打完。"""
    log = Log(zh, table)(0, stage="6-2", bar=True, level=9, health=[40, 1]).shop(1, "Olaf Taric - - -", 10)(40, bar=False)
    assert [now(log.rows, zh, table, t, quiet=q).over for t, q in ((120, False), (70, True), (120, True))] == [False, False, True]


def test_watching_from_the_middle_we_cannot_tell_what_is_locked(zh, table):  # noqa: F811
    """半路才看的：以前商店里来过谁不知道，不能说哪个英雄没解锁。"""
    late = now(played(zh, table)[0], zh, table, 30.0)
    assert not late.whole and late.hand.sealed == frozenset()
    log = Log(zh, table)(0, bar=True, stage="2-1", level=4).shop(1, "Nasus Olaf Taric Sett", 10)
    log(40, stage="2-2").shop(41, "Thresh Olaf Taric Sett", 12)
    first, second = now(log.rows, zh, table, 30.0), now(log.rows, zh, table, 50.0)
    assert first.whole and unit("Thresh") in first.hand.sealed and first.opened == ()
    assert unit("Thresh") not in second.hand.sealed and second.opened == (unit("Thresh"),)      # 来过商店，就是解锁了


def test_an_unsure_icon_counts_only_when_it_stays(zh, table):  # noqa: F811
    """被压着、没把握的那件：连着看到两秒，其中有一眼看得清楚，才算。"""
    sword, vest = bench("BFSword ChainVest")
    log = Log(zh, table)(0, bar=True, stage="2-1", level=4).board(3, "Olaf Taric")(20, items=[sword, f"?{vest}"])(24, items=[sword, vest])
    log(24.5, items=[sword, f"?{vest}"])
    parts = lambda t: dict(now(log.rows, zh, table, t).hand.parts)  # noqa: E731
    assert parts(20.5) == parts(23.0) == {sword: 1} and parts(24.2) == parts(30.0) == {sword: 1, vest: 1}


def test_an_empty_slot_that_looks_like_an_item_all_the_time(zh, table):  # noqa: F811
    """真的对局里，空格子一连几分钟都像巨人腰带、像一件神器，只是一直没把握：不能叫人拿它们去合。"""
    gloves, vest = bench("SparringGloves ChainVest")
    ghosts = [f"?{item('GiantsBelt')}", "", "", "?DA_Deathblade"]
    log = Log(zh, table)(0, bar=True, stage="2-1", level=4, items=[gloves, vest]).board(3, "Olaf Taric")(37, items=[gloves, vest, *ghosts])
    log(60, items=[gloves, *ghosts])(90, items=[gloves, vest, *ghosts])(150, items=[gloves, vest])
    for t in (50, 80, 120, 160):
        seen = now(log.rows, zh, table, t)
        assert set(seen.bench) <= {gloves, vest} and set(seen.hand.parts) <= {gloves, vest} and not seen.hand.built


def test_parts_on_champions_are_not_on_the_bench(zh, table):  # noqa: F811
    """散件先后带到英雄身上：手里还算有（卖了能拿回来），可是装备栏里没了，不能再叫人拿去合。"""
    log = Log(zh, table)(0, bar=True, stage="2-1", level=4).board(3, "Olaf Taric")(5, items=bench("BFSword SparringGloves ChainVest"))
    log(20, items=bench("SparringGloves ChainVest"))(30, items=bench("ChainVest"))
    before, after = now(log.rows, zh, table, 15), now(log.rows, zh, table, 35)
    assert Counter(before.bench) == before.hand.parts == Counter(bench("BFSword SparringGloves ChainVest"))
    assert list(after.bench) == bench("ChainVest") and after.hand.parts == before.hand.parts


def test_parts_just_used_are_not_on_the_bench(zh, table):  # noqa: F811
    """开着四选一的面板时，没把握的那格看不够久，整个装备栏要等面板关了才重新算数；刚用掉的不能等到那时候才去掉。"""
    unsure, start = f"?{item('ChainVest')}", Log(zh, table)(0, bar=True, stage="3-1", level=5).board(3, "Olaf Taric")
    log = start(5, items=bench("ChainVest BFSword SparringGloves"))(6, items=[unsure, *bench("BFSword SparringGloves")])
    log(20, bar=False, choice={"kind": "item", "cards": ["DA_InfinityEdge"]})
    log(21, items=["", *bench("BFSword SparringGloves")])(22, items=[unsure, *bench("BFSword SparringGloves")])(24, items=[unsure, *bench("SparringGloves")])
    seen = lambda t: Counter(now(log.rows, zh, table, t).bench)  # noqa: E731
    assert seen(23) == Counter(bench("ChainVest BFSword SparringGloves")) and seen(25) == Counter(bench("ChainVest SparringGloves"))


def test_parts_covered_by_the_mouse_were_not_used(zh, table):  # noqa: F811
    """说明框挡住了两个散件：过几秒就好，不能当成刚合成了一件。挡得太久，才当真的没了。"""
    log = Log(zh, table)(0, bar=True, stage="2-2", level=4).board(3, "Olaf Taric")(5, items=bench("BFSword SparringGloves ChainVest"))
    log(20, items=["", "", *bench("ChainVest")])
    seen = lambda t: now(log.rows, zh, table, t)  # noqa: E731
    assert not seen(25).hand.built and seen(25).hand.parts == Counter(bench("BFSword SparringGloves ChainVest")) and list(seen(25).bench) == bench("ChainVest")
    assert seen(25).soon == 26 and list(seen(27).hand.built) == [EDGE]
    log(26, items=bench("BFSword SparringGloves ChainVest"))
    assert not seen(30).hand.built


def test_an_item_being_dragged_is_seen_twice(zh, table):  # noqa: F811
    """拖着大剑经过装备栏，认出两把：不能叫人拿两把去合。停了两秒，才是又来了一把。"""
    sword, vest = bench("BFSword ChainVest")
    log = Log(zh, table)(0, bar=True, stage="2-2", level=4).board(3, "Olaf Taric")(5, items=[sword, vest])(20, items=[sword, vest, sword])
    first, later = now(log.rows, zh, table, 21), now(log.rows, zh, table, 22.5)
    assert first.soon == 22 and Counter(first.bench) == first.hand.parts == {sword: 1, vest: 1}
    assert Counter(later.bench) == later.hand.parts == {sword: 2, vest: 1}
    both = Log(zh, table)(0, bar=True, stage="2-2", level=4).board(3, "Olaf Taric")(5, items=[])(20, items=[sword, sword])
    assert now(both.rows, zh, table, 20.5).hand.parts == {sword: 2}                                    # 一起来的两把都是真的


def test_only_the_game_being_played(zh, table):  # noqa: F811
    first, end = played(zh, table)
    again = Log(zh, table)(end + 60, bar=True, stage="1-2", level=2, gold=3)(end + 100, stage="1-3")(end + 140, stage="1-4")(end + 180, stage="2-1")
    rows = [*first, *again.rows]
    assert this_game(rows, end + 200) == again.rows
    assert [r.stage for r in now(rows, zh, table, end + 200).rounds] == ["1-2", "1-3", "1-4", "2-1"]


# ---- 首选 ----------------------------------------------------------------------


def test_a_round_number_is_not_believed_at_once(zh, table):  # noqa: F811
    """回合号一下子跳回好几回合：要看够几秒才算又开了一局。那几秒里还是原来那一局，不能出错。"""
    log = Log(zh, table)(0, bar=True, stage="3-6", level=6).shop(1, "Nasus Olaf Taric Sett", 10)(30, stage="5-1").shop(31, "Olaf Taric Sett Nasus", 20)
    log(60, stage="2-1").shop(61, "Sett Nasus Olaf Taric", 4)
    assert [now(log.rows, zh, table, t).stage for t in (59, 60.5, 63, 65.5, 67)] == ["5-1", "5-1", "5-1", "5-1", "2-1"]


def look(planner, log: Log, *times: float, **how):  # noqa: F811
    """一条条喂，每到一个时刻看一眼。"""
    coach, rows, out = Coach(planner, **how), sorted(log.rows, key=lambda r: r.t), []
    for t in times:
        while rows and rows[0].t <= t:
            coach.feed(rows.pop(0))
        out.append(coach.look(t))
    return out


def seen(planner, hand: Hand) -> Seen:  # noqa: F811
    """手里是这些时看到的局面。"""
    on = tuple(sorted(hand.on))
    rnd = Round("{}-{}".format(*hand.now), 0.0, 60.0, board=BoardGuess(on, dict.fromkeys(on, 1.0)) if on else None, health=100, level=6)
    return Seen(Now("{}-{}".format(*hand.now), 0.0, hand, None, (rnd,), (), {}), tuple(lines(planner, hand)))


@pytest.fixture
def turning(zh, table):  # noqa: F811
    """场上是德莱文那套，3-5 商店里来了锤石，买了以后换上古典乐的人。"""
    log = Log(zh, table)(0, bar=True, stage="2-1", level=4, health=[100, 1]).shop(1, "Draven Braum Olaf Illaoi Ashe", 20).board(3, "Draven Braum Olaf Illaoi")
    for i, stage in enumerate(("2-2", "2-3", "2-5", "2-6", "2-7", "3-1", "3-2", "3-3"), 1):
        log(40 * i, stage=stage, gold=20 + i).board(40 * i + 4, "Draven Braum Olaf Illaoi")
    log(360, stage="3-5", level=6).board(364, "Draven Braum Olaf Illaoi").shop(361, "Thresh Mel Jhin Galio KSante", 50)
    log.shop(370, "- - - - -", 32).board(380, "Thresh Mel Jhin Galio KSante Draven")
    return log(400, stage="3-6").board(404, "Thresh Mel Jhin Galio KSante Draven")


def test_the_pick_changes_with_a_reason(planner, turning):  # noqa: F811
    start, before, bought, after, later = look(planner, turning, 30, 355, 395, 410, 420)
    assert {v.pick.comp.id for v in (start, before, bought)} == {DRAVEN} and bought.since == "2-1"       # 刚买，原来那几个还在手里
    assert after.pick.comp.id == THRESH and (after.since, after.why) == (later.since, later.why) and after.since == "3-6"
    assert after.why.startswith("刚到手的 ") and "锤石" in after.why                                       # 和原来那条还排第一时比，多了谁
    assert after.routes[0] is after.pick and [r.comp.id for r in after.routes].count(DRAVEN) == 1        # 原来那条还列着


def test_the_pick_does_not_jump_for_a_little_more(planner, turning):  # noqa: F811
    """新的那条没高出多少就不换：分寸调得很大时，一直是原来那条。"""
    steady = look(planner, turning, 30, 355, 395, 410, margin=99.0)
    assert {v.pick.comp.id for v in steady} == {DRAVEN} and steady[-1].since == "2-1"


def test_an_item_alone_does_not_change_the_pick(planner, zh, table):  # noqa: F811
    """掉了装备、选完海克斯只说合什么：同一回合里别的路追上来了，也等到下一回合再看要不要换。"""
    log = Log(zh, table)(0, bar=True, stage="2-1", level=4, health=[100, 1]).board(3, "Olaf Taric")
    draven, ashe = zh.comp(DRAVEN), zh.comp(ASHE)
    worth = lambda comp, i: dict(planner.items(comp, Hand(built=Counter({i: 1})))).get(i, 0.0)  # noqa: E731
    want = max((i.id for i in zh.items.values() if len(i.composition) == 2), key=lambda i: worth(draven, i) - worth(ashe, i))
    log(21, items=[want] * 3)(60, stage="2-2")
    first, later, next_round = look(planner, log, 20, 30, 70, margin=0.0)
    assert later.pick.comp.id == first.pick.comp.id == ASHE and later.since == "2-1"
    assert max(r.score for r in later.routes) > later.pick.score + 0.5                 # 换的话早换了
    assert next_round.pick.comp.id == DRAVEN and next_round.since == "2-2" and next_round.why == f"{zh.name(want)} 正合它用"


def test_routes_on_the_list_are_not_pushed_out_by_a_little(planner):  # noqa: F811
    """列着的几条，别的路要高出那么多分才顶得掉；指路的纹章指的那条不管这些。"""
    comps = {c.id: c for c in planner.comps}
    hand = Hand(copies={unit("Olaf"): 1, unit("Taric"): 1}, on=frozenset(units("Olaf Taric")), now=(2, 1))
    plain = [r.comp.id for r in follow(planner, hand).routes]
    (out,) = set(comps) - set(plain)
    scores = {r.comp.id: r.score for r in follow(planner, hand, stay=[(comps[out], 99.0)]).routes}
    assert out in scores and set(plain[:2]) < set(scores) and scores[out] < scores[plain[1]]       # 顶掉的是最后一条，先后还是照分数
    gap = follow(planner, hand).routes[2].score - scores[out]
    assert out not in [r.comp.id for r in follow(planner, hand, stay=[(comps[out], gap - 0.01)]).routes]
    name = next(iter(comps[plain[2]].name_ids))
    led = follow(planner, replace(hand, led=frozenset({name})), stay=[(comps[c], 99.0) for c in (out, *plain[:2])]).routes
    assert name in led[0].comp.name_ids and len(led) == 3


def test_a_route_under_way_does_not_become_too_late(planner):  # noqa: F811
    """追低费的路过了最晚的回合：看到过已经在走，场上换了两个人也不会又说来不及；没在走过的不列。"""
    slow = next(c for c in planner.comps if OPEN[planner.level(c)][1] < (9, 9))
    latest = OPEN[planner.level(slow)][1]
    late = (latest[0], latest[1] + 1)
    mine = [u for u in slow.units if u not in planner.main(slow)][:3]
    others = [u for u in planner.snap.units if u not in slow.units][:4]
    on = lambda *who, at: Hand(copies=dict.fromkeys(who, 1), on=frozenset(who), now=at)  # noqa: E731
    going, thin = on(*mine, at=late), on(*mine[:2], *others, at=(late[0], late[1] + 1))
    coach = Coach(planner, margin=99.0)
    coach.think(seen(planner, on(*mine, at=latest)))
    coach._pick = slow                                                                             # 首选是它
    assert coach.think(seen(planner, going)).pick.comp.id == slow.id and slow.id in coach.going
    assert not in_time(planner, thin, slow) and coach.think(seen(planner, thin)).pick.comp.id == slow.id
    fresh = Coach(planner, margin=99.0)
    fresh._pick = slow
    view = fresh.think(seen(planner, thin))
    assert slow.id not in [r.comp.id for r in view.routes] and (view.pick is None or "来不及搭了" in view.why)


def test_every_switch_makes_the_next_one_harder(planner, turning):  # noqa: F811
    """grow：换过一次以后，再换就要高出更多。"""
    coach = Coach(planner, margin=1.0, grow=0.5)
    assert coach._more == 1.0
    for r in turning.rows:
        coach.feed(r)
    for t in (30, 355, 395, 410):
        coach.look(t)
    assert coach.look(420).pick.comp.id == THRESH and coach._more == 1.5


def wearing(comp, at, **more) -> Hand:
    """手里正好是这条路最后的那套人。"""
    return Hand(copies=dict.fromkeys(comp.units, 1), on=frozenset(comp.units), now=at, **more)


def test_one_switch_a_round_at_most(planner):  # noqa: F811
    """搜牌的那一回合每来一张四费都会再看一眼：换过一次的，这回合不再换，下一回合再看。"""
    one, two, three = (planner.snap.comp(i) for i in (DRAVEN, THRESH, QIYANA))
    coach = Coach(planner, margin=0.0, grow=0.0)
    picks = [coach.think(seen(planner, wearing(c, at))).pick.comp.id for c, at in ((one, (4, 1)), (two, (4, 2)), (three, (4, 2)), (three, (4, 3)))]
    assert picks == [DRAVEN, THRESH, THRESH, QIYANA]


def test_two_routes_pointed_at_do_not_take_turns(planner):  # noqa: F811
    """两条路都被指着（同一个羁绊的两个主 C）：谁高一点就把谁提到最前，会来回跳。也要高出那么多分才换，原来的首选也一直列着。"""
    one, two = (planner.snap.comp(i) for i in (DRAVEN, THRESH))
    both = frozenset({one.units[0], two.units[0]})
    assert all(both & set(c.name_ids) for c in (one, two))
    assert follow(planner, wearing(two, (3, 5), led=both)).pick.comp.id == THRESH
    assert follow(planner, wearing(two, (3, 5), led=both), stay=[(one, 99.0)]).routes[0].comp.id == DRAVEN
    coach = Coach(planner, margin=99.0)
    views = [coach.think(seen(planner, wearing(c, at, led=both))) for c, at in ((one, (3, 2)), (two, (3, 5)), (one, (3, 6)), (two, (4, 1)))]
    assert [v.pick.comp.id for v in views] == [DRAVEN] * 4


def test_the_route_pointed_at_wins_once(planner):  # noqa: F811
    """刚拿到指路的纹章，马上换到它指的那条；以后别的路高出够多，还是会换走，不会又被它拉回来。"""
    one, two = (planner.snap.comp(i) for i in (DRAVEN, THRESH))
    led = frozenset({two.units[0]})
    coach = Coach(planner, margin=1.0, grow=0.0)
    hands = (wearing(one, (2, 5)), wearing(one, (2, 5), led=led), wearing(one, (2, 6), led=led), wearing(one, (2, 7), led=led))
    assert [coach.think(seen(planner, h)).pick.comp.id for h in hands] == [DRAVEN, THRESH, DRAVEN, DRAVEN]


def test_a_flash_of_a_wrong_round_is_not_a_new_game(planner, turning):  # noqa: F811
    """回合号闪了一下认错，又退回来：还是这一局，首选不重新挑。"""
    turning(413, stage="3-7")(414, stage="3-6")
    *_, flash, after = look(planner, turning, 30, 355, 410, 413.5, 420, margin=99.0)
    assert after.now.stage == "3-6" and after.since == flash.since == "2-1" and after.pick.comp.id == DRAVEN


def test_a_new_game_starts_from_scratch(planner, turning, zh, table):  # noqa: F811
    turning(500, stage="1-2", level=2)(540, stage="1-3")(580, stage="1-4")(620, stage="2-1").shop(621, "Ashe Nasus Taric Sett Kennen", 10).board(625, "Olaf Taric")
    first, start, second = look(planner, turning, 410, 550, 640)
    assert first.pick.comp.id == THRESH and start.routes == () and start.now.stage == "1-3"          # 第一阶段还不排
    assert second.since == "2-1"


@pytest.fixture
def rolling(zh, table):  # noqa: F811
    """走德莱文，4-3 到了 7 级。rolling(血, *(几点, 几块))：那几眼的金币。"""
    def make(health: int, *gold: tuple[float, int]) -> Log:
        log = Log(zh, table)(0, bar=True, stage="4-1", level=7, xp=[8, 60], health=[health, 6]).shop(1, "Draven Draven Draven Braum Olaf", 60)
        log.shop(2, "- Draven Draven Braum Olaf", 57).shop(3, "- - Draven Braum Olaf", 54).shop(4, "- - - Braum Olaf", 51)
        log.board(6, "Draven Braum Olaf Illaoi Kaisa Vayne Samira")(40, stage="4-3")
        for t, coins in gold:
            log(t, gold=coins)
        return log

    return make


def test_a_round_is_not_full_of_second_thoughts(planner, rolling):  # noqa: F811
    """该全搜的时候，钱在两块上下跳、卖一张牌，还是搜；血认错一眼，不会忽然叫人全搜。"""
    says = lambda log, *times: [v.spend.rolling for v in look(planner, log, 20, *times)[1:]]  # noqa: E731
    dying = rolling(12, (42, 9), (50, 3), (52, 1), (54, 2), (56, 0), (58, 1), (60, 3), (62, 1))
    assert says(dying, 46, 51, 53, 55, 57, 59, 61, 63) == [True] * 8
    healthy = rolling(90, (42, 45))(50, health=[1, 8])(57, health=[90, 6])(60, health=[1, 8])(63, health=[90, 6])
    assert says(healthy, 46, 51, 54, 56, 58, 61, 64) == [False] * 7
    healthy = rolling(90, (42, 64), (50, 58), (54, 50), (56, 52), (58, 51), (60, 54), (64, 61))
    assert says(healthy, 46, 51, 55, 57, 59, 61, 65) == [True, True, False, False, False, False, True]


def test_what_is_said_before_the_pay_does_not_hold(planner, rolling):  # noqa: F811
    """回合刚开始还没发工资：照旧的钱说的不算数，发了钱照新的说。"""
    first, paid, after = (v.spend for v in look(planner, rolling(90, (39, 48), (42.2, 54)), 20, 41, 43, 50)[1:])
    assert not first.rolling and paid.rolling and after.rolling and paid.roll == 4


def test_data_renewed_while_playing(planner, details, turning):  # noqa: F811
    coach = Coach(planner)
    for r in turning.rows:
        if r.t <= 355:
            coach.feed(r)
    before = coach.look(355)
    coach.renew(Planner(planner.snap, details))
    after = coach.look(356)
    assert (after.pick.comp.id, after.since, after.why) == (before.pick.comp.id, before.since, before.why)
    gone = {k: v for k, v in details.items() if k != DRAVEN}
    coach.renew(Planner(planner.snap, gone))                                                          # 原来的首选不在新数据里了：重新挑
    assert coach.look(357).pick.comp.id != DRAVEN


def test_why_it_is_the_pick(planner):  # noqa: F811
    """头一次说的照现在的分；换过的说哪一样让它追上来的。"""
    comp = {c.id: c for c in planner.comps}
    start = Hand(copies={unit("Ashe"): 2, unit("Nasus"): 1}, now=(2, 5))
    route = lambda hand, ident: next(r for r in follow(planner, hand).routes if r.comp.id == ident)  # noqa: E731
    assert because(planner, None, start, None, route(start, ASHE))
    later = replace(start, copies={**start.copies, unit("Thresh"): 2, unit("Jhin"): 1}, now=(3, 5))
    assert because(planner, start, later, comp[ASHE], route(later, THRESH)) in ("过了 3-5，主宰 艾希 来不及搭了", "关键牌到手了：锤石 2 张、烬 1 张")
    built = replace(start, built=Counter({EDGE: 1}), copies={unit("Draven"): 1})
    assert "无尽之刃" in because(planner, replace(built, built=Counter()), built, comp[ASHE], route(built, DRAVEN))


def test_the_old_pick_can_never_be_unlocked(planner, details):  # noqa: F811
    """原来那条的主要英雄过了时机、再也解锁不了：照直说，不说别的那条哪里更好。"""
    snap = planner.snap
    ashe = replace(snap.units[unit("Ashe")], unlock="在第2阶段选秀前刷新4次。")
    late = Planner(replace(snap, units={**snap.units, ashe.id: ashe}), details)
    start = Hand(copies={unit("Nasus"): 1, unit("Draven"): 1}, sealed=frozenset({ashe.id}), now=(2, 3))
    new = next(r for r in follow(late, start).routes if r.comp.id == DRAVEN)
    say = lambda hand: because(late, start, hand, late.snap.comp(ASHE), new)  # noqa: E731
    assert "解锁不了" not in say(start) and say(replace(start, now=(2, 4))) == "艾希 再也解锁不了，主宰 艾希 不走了"


# ---- 提醒 ----------------------------------------------------------------------


def scene(planner, stage: str, *, on="", copies=None, parts="", built=(), sealed=(), shop="", streak=0, health=100, level=6, opened=(), routes=None, **last):  # noqa: F811
    """编一个局面。"""
    board = units(on)
    hand = Hand(Counter(built), Counter(bench(parts)), {u: 1 for u in board} | {unit(k): v for k, v in (copies or {}).items()}, {},
                tuple(map(int, stage.split("-"))), frozenset(sealed), frozenset(board))
    rnd = SimpleNamespace(board=SimpleNamespace(units=board, emblems=()), health=health, level=level, stars={})
    seen = Now(stage, 0.0, hand, None, (rnd,), (), {"shop": list(units(shop)), "level": level, **last}, streak, tuple(bench(parts)), opened=tuple(opened))
    found = follow(planner, hand).routes
    if routes:
        found = tuple(planner.route(planner.snap.comp(i), hand, planner.items(planner.snap.comp(i), hand), 0.0, ready=True) for i in routes)
    return T.Scene(planner, seen, found)


def said(rule, s) -> list[str]:
    return [t.text for t in rule(s)]


def test_dear_cards_in_the_shop_are_called_out(planner):  # noqa: F811
    s = scene(planner, "3-5", on="Nasus KSante", shop="Olaf Thresh Jhin", gold=3, routes=[THRESH, DRAVEN])
    assert said(T.buying, s) == ["锤石（4 费）：首选用得上，还差 1 块", "烬（4 费）：首选用得上，还差 1 块"]
    assert said(T.buying, scene(planner, "3-5", on="Nasus", copies={"Thresh": 3, "Jhin": 2}, shop="Thresh Jhin", gold=30, routes=[THRESH])) == [
        "烬（4 费）：首选用得上，手里 2 张，买了就 2 星"]                                                      # 锤石两星了；烬在备战席上，也写买了就 2 星
    assert said(T.buying, scene(planner, "3-5", on="Nasus", shop="Jhin", gold=30, routes=[DRAVEN, THRESH])) == ["烬（4 费）：锤石那条用得上"]


def test_a_star_within_reach_is_called_out(planner):  # noqa: F811
    """场上的人再来一两张就升星的，几条路都用不上也说；钱不够凑齐、不在场上、要换下去的、打的时候看到已经 2 星的不说。"""
    def shop(names: str, gold: int = 30, on: str = "Ziggs Nasus", carry: str = "Ziggs", seen: int = 1, **have) -> list[str]:
        s = scene(planner, "3-2", on=on, copies=have or {"Ziggs": 2}, shop=names, gold=gold, routes=[THRESH])
        s.now.rounds[-1].stars[unit("Ziggs")] = seen
        return said(T.buying, replace(s, stand=Stand(unit(carry), unit("KSante"), units(on))))

    assert shop("Ziggs Olaf") == ["吉格斯（1 费）：场上的临时主 C，买了就 2 星"]
    assert shop("Ziggs Ziggs", Ziggs=1) == ["吉格斯（1 费）：场上的临时主 C，买 2 张就 2 星"] and shop("Ziggs Ziggs", gold=1, Ziggs=1) == []
    assert shop("Ziggs", Ziggs=1) == shop("Ziggs", Ziggs=3) == shop("Ziggs", on="Nasus", carry="Nasus") == shop("Ziggs", seen=2) == []
    assert shop("Ziggs", carry="Nasus") == ["吉格斯（1 费）：场上有他，买了就 2 星"]
    assert shop("Jhin", on="Jhin Nasus", carry="Jhin", Jhin=2) == ["烬（4 费）：首选用得上，手里 2 张，买了就 2 星"]
    assert shop("Jhin", gold=3, on="Jhin Nasus", carry="Jhin", Jhin=2) == ["烬（4 费）：首选用得上，手里 2 张，还差 1 块"]


def test_a_card_that_makes_the_board_stronger_is_called_out(planner):  # noqa: F811
    """几条路都用不上，可是买了上场马上能强不少的，也说好在哪；买得起才说。首选用得上的在前。"""
    def shop(names: str, *better: Find, at: str = "3-2", gold: int = 34, up: bool = False, **have) -> list[str]:
        s = scene(planner, at, on="Ziggs Nasus", copies=have, shop=names, gold=gold, routes=[THRESH])
        return said(T.buying, replace(s, stand=Stand(unit("Ziggs"), unit("Nasus"), units("Ziggs Nasus"), up=up, better=better)))

    opens = Find(unit("Senna"), 1, 3.4, .1, "给吉格斯多开 迅击鼓手 3", units("Ziggs Nasus Senna"))
    fills = Find(unit("Olaf"), 1, 1.4, .1, "", units("Ziggs Nasus Olaf"))
    pair = Find(unit("Sett"), 2, 2.0, .1, "再来 1 张就 2 星", units("Ziggs Sett"))
    assert shop("Senna Jhin", opens) == ["烬（4 费）：首选用得上", "赛娜（3 费）：现在就能上，给吉格斯多开 迅击鼓手 3"]
    assert shop("Senna", opens, up=True) == ["赛娜（3 费）：升完就能上，给吉格斯多开 迅击鼓手 3"]
    assert shop("Senna", opens, gold=2) == shop("Senna") == shop("Olaf", opens) == []
    assert shop("Sett", pair, Sett=2) == ["瑟提（1 费）：买了就 2 星，现在就能上"]
    s = scene(planner, "3-2", on="Ziggs Nasus Sett", copies={"Sett": 2}, shop="Sett", gold=34, routes=[THRESH])                       # 正要换下他：说清楚升了星就不用换
    assert said(T.buying, replace(s, stand=Stand(unit("Ziggs"), unit("Nasus"), units("Ziggs Nasus Olaf"), better=(pair,)))) == ["瑟提（1 费）：买了就 2 星，就不用换下他"]
    # 几条路都用不上的新人：只说最强的一张，三阶段要强得多，买了少拿利息的不说
    assert shop("Olaf Senna", opens, fills) == ["赛娜（3 费）：现在就能上，给吉格斯多开 迅击鼓手 3"] == shop("Senna", opens, gold=53)
    assert shop("Olaf Senna", opens, fills, at="2-5", gold=32) == ["奥拉夫（1 费）：现在就能上"] and shop("Senna", opens, gold=32) == []
    assert shop("Olaf", fills) == shop("Olaf", fills, at="4-1") == [] and shop("Olaf", fills, at="2-5") == ["奥拉夫（1 费）：现在就能上"]


def test_buying_somebody_who_is_being_taken_off(planner):  # noqa: F811
    """一边叫买、一边叫换下同一个人：写清楚先放备战席，还是升了星就不用换。正要卖掉、把装备交出去的不叫人买。"""
    def shop(*better: Find, at: str = "3-2", heirs=(), **have) -> list[str]:
        s = scene(planner, at, on="Jhin Nasus", copies=have, shop="Jhin", gold=34, routes=[DRAVEN, THRESH] if heirs else [THRESH])
        return said(T.buying, replace(s, stand=Stand("", "", units("Nasus Olaf"), better=better, heirs=heirs)))

    assert shop() == ["烬（4 费）：首选用得上，手里 1 张，先放备战席"]
    assert shop(Jhin=2) == ["烬（4 费）：首选用得上，手里 2 张，买了就 2 星，先放备战席"]
    assert shop(Find(unit("Jhin"), 2, .2, .1, "再来 1 张就 2 星", units("Nasus Jhin")), Jhin=2) == ["烬（4 费）：首选用得上，手里 2 张，买了就 2 星，就不用换下他"]
    assert shop(heirs=((unit("Jhin"), unit("Olaf")),)) == []


def test_nobody_another_tip_asks_for_is_called_useless(planner, details):  # noqa: F811
    """备战席上的：再来一张会喊买的、凑得上解锁条件的，不说用不上。四阶段起别的路用得上的不喊买了，也就不用留。"""
    def kept(stage: str, *, using=planner, **more) -> tuple[str, ...]:
        s = scene(using, stage, on="Nasus KSante", copies=dict.fromkeys(("Jhin", "Olaf", "Mel"), 1), **more)
        return tuple(sorted(T.keeping(replace(s, stand=Stand(unit("Nasus"), unit("KSante"), units("Nasus KSante"), spare=units("Jhin Olaf Mel"))))))

    assert kept("3-5", routes=[THRESH]) == kept("4-2", routes=[THRESH, DRAVEN]) == kept("3-5", routes=[DRAVEN, THRESH]) == units("Jhin Mel")
    assert kept("4-2", routes=[DRAVEN, THRESH]) == ()
    qiyana = lambda stage: T.keeping(replace(s := scene(planner, stage, on="Nasus", copies={"Qiyana": 1}, routes=[THRESH, QIYANA]), stand=Stand("", "", (), spare=units("Qiyana"))))  # noqa: E731
    assert qiyana("2-3") == {unit("Qiyana")} and qiyana("4-2") == frozenset()                                # 别的路的关键牌，没定下来以前先拿着
    info = replace(planner.snap.units[unit("Thresh")], unlock="1个【奥拉夫】弈子。")
    mine = Planner(replace(planner.snap, units={**planner.snap.units, info.id: info}), details)
    assert kept("3-6", using=mine, routes=[THRESH], sealed=[info.id]) == units("Jhin Mel Olaf")
    stand = Stand("", "", (), keep=units("Sett"), spare=units("Jhin Olaf"), heirs=((unit("Nasus"), unit("KSante")),))
    held = stand.hold(units("Olaf Mel"))
    assert held.keep == units("Sett Olaf") and held.spare == units("Jhin") and stand.hold(()) is stand and stand.sold == {unit("Nasus")}


def test_the_wish_list_comes_right_before_and_during_the_carousel(planner):  # noqa: F811
    s = lambda stage, **more: scene(planner, stage, on="Nasus KSante Galio", parts="BFSword", routes=[THRESH, DRAVEN], **more)  # noqa: E731
    parts, heroes = said(T.wishes, s("3-3"))
    assert parts.startswith("散件想要 ") and "合 " in parts and heroes.startswith("英雄想要 ")
    assert said(T.wishes, s("3-4", bar=False)) == [parts, heroes]
    assert said(T.wishes, s("3-4", bar=True)) == said(T.wishes, s("3-2")) == said(T.wishes, s("1-3")) == []     # 选完回到自己棋盘了
    assert "锤石" in heroes and "锤石" not in said(T.wishes, s("3-3", sealed=units("Thresh")))[-1]              # 没解锁的选秀里不想
    others = lambda stage: set(T.wanted_heroes(s(stage))) - set(planner.snap.comp(THRESH).units)  # noqa: E731
    assert others("3-3") and not others("4-3")                                                              # 多半定下来以后只想首选的


def test_an_empty_bench_still_has_wishes(planner):  # noqa: F811
    """装备栏空着，拿哪种散件都合不出东西：想要的是最想合的那件要用的。"""
    parts = said(T.wishes, scene(planner, "2-3", on="Draven Braum", routes=[DRAVEN]))[0]
    assert parts.startswith("散件想要 ") and parts.count("（合 ") == 3


def test_locked_heroes(planner, details):  # noqa: F811
    """条件、凑到多少、谁凑得上，赶在哪回合。"""
    snap = planner.snap  # noqa: F811
    info = replace(snap.units[unit("Thresh")], unlock="3个不同的【古典乐】弈子。", unlock_level=7)
    mine = Planner(replace(snap, units={**snap.units, info.id: info}), details)
    s = scene(mine, "3-6", on="KSante Galio", copies={"Jhin": 1}, shop="Mel", sealed=[info.id], routes=[THRESH], level=6)
    (text,) = said(T.unlocking, s)
    classic = {u.id for u in mine.snap.units.values() if any(mine.snap.name(t) == "古典乐" for t in u.traits)}
    count = len(classic & set(units("KSante Galio")))
    assert text.startswith(f"锤石还没解锁：3个不同的【古典乐】弈子。（7 级起才算），场上现在 {count}") and text.endswith("最好赶在 3-7")
    assert ("烬" in text) == (unit("Jhin") in classic) and ("梅尔" in text) == (unit("Mel") in classic)
    assert said(T.unlocking, scene(mine, "3-6", on="KSante", sealed=[info.id], routes=[THRESH], level=5)) == []       # 离 7 级还远
    assert said(T.unlocking, scene(mine, "3-6", on="KSante", routes=[THRESH], level=6)) == []                          # 已经解锁了
    other = lambda **more: said(T.unlocking, scene(mine, "3-6", sealed=[info.id], routes=[DRAVEN, THRESH], level=6, **more))  # noqa: E731
    enough = [mine.snap.short_name(u) for u in sorted(classic - {info.id})][:3]
    assert other(on="Olaf") == []                                                                                      # 别的路要的，还差得远：不说
    assert len(other(on="Olaf", copies={u.split("_")[1][:-2]: 1 for u in sorted(classic - {info.id})[:3]})) == 1, enough    # 手里的人够凑齐了


def test_who_can_leave_after_an_unlock(planner, details):  # noqa: F811
    snap = planner.snap  # noqa: F811
    info = replace(snap.units[unit("Thresh")], unlock="1个【奥拉夫】弈子。")
    mine = Planner(replace(snap, units={**snap.units, info.id: info}), details)
    opened = scene(mine, "3-6", on="Olaf Nasus KSante", opened=[info.id], routes=[THRESH])
    assert said(T.swapping, opened) == ["锤石解锁了，场上的 奥拉夫 首选用不上，可以换下来"]
    assert said(T.swapping, scene(mine, "3-6", on="Olaf Nasus", routes=[THRESH])) == []
    stand = lambda on: replace(opened, stand=Stand(unit("Nasus"), unit("KSante"), units(on)))  # noqa: E731
    assert said(T.swapping, stand("Olaf Nasus KSante")) == [] and len(said(T.swapping, stand("Jhin Nasus KSante"))) == 1      # “现组”里还有他：先不说


def test_when_to_craft(planner):  # noqa: F811
    s = lambda stage, streak=0: scene(planner, stage, on="Draven Braum Olaf Illaoi", parts="BFSword SparringGloves", streak=streak, routes=[DRAVEN])  # noqa: E731
    (plain,) = said(T.crafting, s("3-2"))
    assert plain.startswith("能合 无尽之刃（首选要") and "连赢" not in plain
    assert said(T.crafting, s("2-6", -2)) == [] and said(T.crafting, s("3-2", -4)) == [plain]          # 二阶段连着输不急着合
    (hot,) = said(T.crafting, s("3-2", 4))
    assert hot == f"连赢 4 回合，{plain}。这回合再赢，下回合多拿 2 块"
    assert said(T.crafting, s("3-7", 4)) == [f"连赢 4 回合，{plain}"]                                   # 打野怪不算连胜
    assert said(T.crafting, scene(planner, "3-2", on="Draven", parts="BFSword", routes=[DRAVEN])) == []
    worn = scene(planner, "3-2", on="Draven", parts="BFSword SparringGloves", routes=[DRAVEN])
    assert said(T.crafting, replace(worn, now=replace(worn.now, bench=tuple(bench("BFSword"))))) == []      # 拳套带在英雄身上了


def test_weighing_only_after_creeps(planner):  # noqa: F811
    s = scene(planner, "3-1", on="Draven Braum Nasus", parts="BFSword SparringGloves", routes=[DRAVEN, THRESH], sealed=units("Thresh"))
    first, second = T.weighing(s)
    assert first.items == (EDGE,) and first.on == 3 and unit("Draven") in first.stay and (first.carry, first.need) == (unit("Draven"), 9)
    assert second.sealed == units("Thresh") and second.chance is not None
    assert T.weighing(scene(planner, "3-2", on="Draven", routes=[DRAVEN])) == ()


def test_at_most_five_things_at_once(planner):  # noqa: F811
    s = scene(planner, "3-3", on="Nasus KSante Galio", parts="BFSword SparringGloves ChainVest", shop="Thresh Jhin Mel", gold=50, streak=5)
    assert 1 < len(T.tips(s)) <= T.MOST and len({t.about for t in T.tips(s)}) == len(T.tips(s))


# ---- 记下来 ----------------------------------------------------------------------


def write(journal: Journal, planner, rows, until: float, *, start: float = 0.0, coach=None):  # noqa: F811
    """照实时看的样子记：每两秒看一眼。返回最后一眼时打完以后的那几句。"""
    coach, rows, lines = coach or Coach(planner), [r for r in rows if r.t >= start], ()
    for t in range(int(start), int(until), 2):
        while rows and rows[0].t <= t:
            coach.feed(rows[0])
            journal.feed(rows.pop(0))
        lines = journal.look(t, coach.look(t), planner)
    return lines, coach


def test_what_was_said_is_written_down(planner, zh, table, tmp_path):  # noqa: F811
    """定阵点、打完野怪的回合各记一条；打完以后说他最后走的那条当时列在哪。读数能照样再看一遍。"""
    rows, end = played(zh, table)
    journal = Journal(tmp_path, today=lambda: datetime(2026, 12, 29, 20, 15))
    lines, _ = write(journal, planner, rows, end + 5)
    stages = [r.stage for r in build(rows, zh, table, end)[0].rounds]
    spots = [s for s in stages if s in ("2-2", "2-5", "3-2", "3-5", "4-2") or (s.endswith("-1") and s > "2")]
    assert [s.stage for s in journal.said] == spots and lines[0].startswith("第 2 名，最后走的是 古典乐 锤石")
    assert lines[1].startswith("这几个回合它列在哪：") and all(s in lines[1] for s in spots)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["对局 2026-12-29 20-15.json", "对局 2026-12-29 20-15.readings.jsonl"]
    note = json.loads((tmp_path / "对局 2026-12-29 20-15.json").read_text("utf-8"))
    assert note["end"]["place"] == 2 and note["end"]["comp"] == THRESH and [x["stage"] for x in note["said"]] == spots
    assert all(1 <= len(x["routes"]) <= 3 and x["why"] for x in note["said"])
    saved, meta = load_readings(tmp_path / "对局 2026-12-29 20-15.readings.jsonl")
    assert [(r.kind, r.value) for r in saved] == [(r.kind, r.value) for r in rows] and saved[0].t == 0.0 and meta["end"] == saved[-1].t


def test_every_round_and_every_choice_is_written_down(planner, zh, table, tmp_path):  # noqa: F811
    """每回合说了怎么打记一次；三选一时每张怎么说、选了哪张也记。"""
    log = Log(zh, table)(0, bar=True, stage="2-1", level=4, health=[100, 1]).shop(1, "Nasus KSante Jhin Ashe Olaf", 20).board(3, "Nasus KSante Galio")
    log(10, bar=False, choice={"kind": "augment", "cards": ["DA_ClearMind", "DA_RollingForDays", "DA_CalculatedLoss"]})
    log(20, choice={"kind": "augment", "cards": ["DA_ClearMind", "DA_Cloning", "DA_CalculatedLoss"]})(28, choice=None)(29, bar=True)(30, augments=["DA_ClearMind"])
    log(60, stage="2-2", gold=24).board(64, "Nasus KSante Galio")(70, bar=False, choice={"kind": "item", "cards": [EDGE, "DA_RedBuff"]})
    log(78, choice=None)(79, bar=True)(80, items=[EDGE])(100, stage="2-3", gold=28)
    journal = Journal(tmp_path, today=lambda: datetime(2026, 12, 29, 20, 15))
    write(journal, planner, log.rows, 130)
    journal.save()
    rounds = json.loads((tmp_path / "对局 2026-12-29 20-15.json").read_text("utf-8"))["rounds"]
    assert list(rounds) == ["2-1", "2-2", "2-3"] and all(any(p.startswith(("攒钱：", "搜牌：")) for p in r["plans"]) for r in rounds.values())
    choice = rounds["2-1"]["choice"]["海克斯"]
    assert list(choice["cards"]) == ["清晰头脑", "克隆", zh.name("DA_CalculatedLoss")] and choice["best"] in choice["cards"] and choice["picked"] == "清晰头脑"
    assert (rounds["2-2"]["gold"], rounds["2-3"]["gold"]) == (24, 28)
    forged = rounds["2-2"]["choice"]["装备"]
    assert list(forged["cards"]) == ["无尽之刃", "红霸符"] and forged["best"] == forged["picked"] == "无尽之刃"


def test_two_games_in_a_row_are_two_files(planner, zh, table, tmp_path):  # noqa: F811
    rows, end = played(zh, table)
    clock = iter(datetime(2026, 12, 29, 20, m) for m in (15, 50))
    journal = Journal(tmp_path, today=lambda: next(clock))
    again = [replace(r, t=r.t + end + 100) for r in rows]
    write(journal, planner, [*rows, *again], 2 * end + 105)
    first, second = sorted(tmp_path.glob("*.readings.jsonl"))
    assert [(r.kind, r.value) for r in load_readings(first)[0]] == [(r.kind, r.value) for r in load_readings(second)[0]] == [(r.kind, r.value) for r in rows]
    assert json.loads(second.with_name("对局 2026-12-29 20-50.json").read_text("utf-8"))["end"]["place"] == 2


def test_an_end_that_was_not_the_end(planner, zh, table, tmp_path):  # noqa: F811
    """购买框一分多钟没出现，当成打完了，后来又回来了：还是这一局，接着记在同一个文件里，以前说过的都在。"""
    rows, end = played(zh, table)
    game = build(rows, zh, table, end)[0]
    at = next(r for r in game.rounds if r.stage == "3-2").t0 + 12
    rows = sorted([*(r for r in rows if r.t < at), Reading(at, "bar", False), Reading(at + 110, "bar", True),
                   *(replace(r, t=r.t + 110) for r in rows if r.t >= at)], key=lambda r: r.t)
    journal, coach = Journal(tmp_path, today=lambda: datetime(2026, 12, 29, 20, 15)), Coach(planner)
    ended, before = [], []
    for t in range(0, int(end) + 115, 2):
        while rows and rows[0].t <= t:
            coach.feed(rows[0])
            journal.feed(rows.pop(0))
        lines = journal.look(t, coach.look(t, quiet=at + 95 < t < at + 110), planner)
        if lines:
            ended.append(t)
            before = before or list(journal.said)
    gap = next(b for a, b in zip(ended, ended[1:]) if b > a + 2)
    assert at + 95 < ended[0] < at + 110 < gap and [s.stage for s in before] == ["3-1", "3-2"]
    assert journal.said[:2] == before and lines[0].startswith("第 2 名，最后走的是 古典乐 锤石")
    assert len(list(tmp_path.glob("*.readings.jsonl"))) == 1


def test_without_a_folder_nothing_is_saved(planner, zh, table, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.chdir(tmp_path)
    rows, end = played(zh, table)
    assert write(Journal(), planner, rows, end + 5)[0][0].startswith("第 2 名") and not list(tmp_path.iterdir())


# ---- 考试 ----------------------------------------------------------------------


def test_playing_a_recording_as_if_it_were_live(planner, zh, table):  # noqa: F811
    rows, end = played(zh, table)
    game = build(rows, zh, table, end)[0]
    comp = zh.comp(THRESH)
    minds = [Coach(planner, margin=m) for m in (0.0, 99.0)]
    loose, strict = asif.play(game, stocks(game, zh), comp, {"3-2": 1, "3-5": 0, "4-2": 1}, sorted(rows, key=lambda r: r.t), minds, 1.0)
    assert set(loose.spots) == {"3-2", "3-5", "4-2"} and loose.spots["4-2"][1] == 1
    assert strict.switches.total() <= loose.switches.total() and not loose.wrong and loose.spent and loose.tips
    text = "\n".join(asif.table([loose, strict], "两种分寸"))
    assert text.startswith("== 两种分寸：2 局") and "合起来 前三" in text and "明显的错 0 处" in text and "一局改口几次" in text
    assert "“买”（二、三阶段）他买了：首选用得上的 " in text and "，只为现在能变强的 " in text


def test_the_exam_counts_what_he_crafted_and_why_it_switched(planner, zh, table):  # noqa: F811
    """他在装备栏里合装备的那一刻，小窗写的是不是那件；首选换的时候局面里什么变了。"""
    log = Log(zh, table)(0, bar=True, stage="2-1", level=4, health=[100, 1]).board(3, "Draven Braum Olaf Illaoi")
    log(10, items=bench("BFSword SparringGloves"))(23, items=bench("BFSword"))(25, items=[EDGE])(26, items=[])          # 拖着拳套去合了无尽
    log(40, stage="2-2")(45, items=bench("ChainVest GiantsBelt"))(45.3, items=[])                       # 一掉下来就合了，小窗来不及叫
    log(80, stage="2-3").board(84, "Nasus KSante Galio Jhin").shop(85, "- - - - -", 10)
    log(120, stage="2-5").board(124, "Nasus KSante Galio Jhin")(160, stage="2-6")(200, stage="2-7")(240, stage="3-1")(300)
    game = build(log.rows, zh, table, 300)[0]
    (paper,) = asif.play(game, stocks(game, zh), zh.comp(THRESH), {}, log.rows, [Coach(planner, margin=1.0)], 1.0)
    assert (paper.said["合装备"], paper.done["合装备"], paper.luck["合装备"]) == (1, 1, 1.0) and not paper.wrong
    assert paper.others["没说就合的"] == 1
    assert dict(paper.switches) == {"新的一回合": 1} and paper.back == 0
    text = "\n".join(asif.table([paper], "一局"))
    assert "新的一回合 1；换回刚换掉的 0；2 阶段 1" in text and "他在装备栏里合了 1 件时小窗写着，在里面的 100%（1/1）" in text
    (line,) = paper.log
    assert line.startswith("2-") and " 换 " in line and "（新的一回合）高 " in line


def test_changing_its_mind_is_counted(planner):  # noqa: F811
    """升不升级、搜不搜、场上换谁、能合什么说得不一样了，就是改口；又说回刚才那句的、几秒里就说回去的另外数。"""
    paper = asif._Paper(Coach(planner), {}, True)

    def says(up: bool, tank: str = "", *items: str) -> SimpleNamespace:
        return SimpleNamespace(spend=SimpleNamespace(up=up, rolling=False), stand=Stand("", tank, ()), tips=(T.Tip("合装备", "", items=items), T.Tip("缺", "", items=("重伤",))), guests=())

    for t, view in ((0, says(False)), (10, says(True)), (13, says(False)), (20, says(False, "甲")), (40, says(True, "乙", EDGE)), (60, says(False, "甲", EDGE))):
        paper._listen(t, view)
    assert paper.out.turns == {"升级": 4, "临时主 C 主坦": 3, "能合什么": 1}
    assert +paper.out.returns == {"升级": 3, "临时主 C 主坦": 1} and +paper.out.quick == {"升级": 1}


def test_changing_its_mind_about_the_extras_is_counted(planner):  # noqa: F811
    """打开了“另外推荐开史密奇、吃合奏”的，这几句也数。留意谁跟着商店变，不算改口。"""
    paper, seen = asif._Paper(Coach(planner), {}, True), []
    name = planner.name("DA_Smeech19")
    for collab, team in (("再来 1 个就能开：留意 凯南", "Jhin Mel"), ("再来 1 个就能开：留意 永恩", "Mel Jhin"), ("开着 3 个，先别拆", "Jhin Olaf")):
        guests = (T.Tip("合奏", collab), T.Tip(name, "到 9 级……", units(team)), T.Tip("后期", f"首选外挂 {name}。她要……"))
        paper._listen(0.0, SimpleNamespace(spend=None, stand=None, tips=(), guests=guests))
        seen.append(dict(paper.out.turns))
    assert seen == [{}, {}, {"合奏": 1, name: 1}]


def test_updates_wait_for_things_to_settle(zh):  # noqa: F811
    """读数变了过一会儿才算；没有新的读数，有样东西看够了也算一次。"""
    log = Log(zh)(1.0, gold=3)(1.2, level=4)(1.4, gold=5)(20.0, gold=6)
    assert list(asif.moments(log.rows, 1.0)) == [1.5, 20.5]
    assert list(asif.moments(Log(zh)(1.0, gold=3)(1.6, gold=4)(1.9, gold=5).rows, 1.0)) == [1.5, 2.5]
    looked = [0.0]                                                    # 4.2、23、23.5 秒各有一样看够了；离上一次不到一秒的等一等
    for t in asif.moments(log.rows, 1.0, lambda: min((x for x in (4.2, 23.0, 23.5) if x > looked[-1]), default=math.inf)):
        looked.append(t)
    assert looked[1:] == [1.5, 4.2, 20.5, 23.0, 24.0]
