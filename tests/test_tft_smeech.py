"""史密奇路线：快到 9 级时说临时换谁凑齐羁绊（dev/smeech.py）。局面是编的，换法在 test_tft_wide.py 里考过。"""

from __future__ import annotations

import dataclasses
from dataclasses import replace
from types import SimpleNamespace

import pytest

from test_tft_coach import said, scene
from test_vod_game import Log
from tft_fake import DRAVEN, THRESH, details, planner, snap  # noqa: F401
from tft_helper import wide
from tft_helper.dev import tips as T
from tft_helper.dev.coach import Coach
from tft_helper.dev.lineup import Stand
from tft_helper.dev.nine import Team
from tft_helper.dev.routes import Planner
from tft_helper.dev.smeech import SMEECH, Nine, Smeech
from tft_helper.vod import asif
from tft_helper.vod.game import build
from tft_helper.vod.stock import stocks
from vod_fake import table, unit, units, zh  # noqa: F401

BOARD = "Thresh Jhin Galio KSante Lucian Mel Senna Ekko"                  # 像 古典乐 锤石，没有史密奇，开着 6 个
WIDE = "Thresh Jhin Galio KSante Lucian Senna Ekko Kennen Olaf"           # 换好以后，正好开 9 个


@pytest.fixture
def ask(planner):  # noqa: F811
    """ask("5-1", 9, 场上, ……) → 怎么说。"""
    def make(stage: str, level: int, on: str = BOARD, routes=(THRESH,), sealed=(SMEECH,), bench=(), worn=(), before=(), eager=False, **more) -> Nine | None:
        s = scene(planner, stage, on=on, routes=list(routes), sealed=sealed, level=level, **{"health": 60, **more})
        rounds = tuple(SimpleNamespace(board=SimpleNamespace(units=units(names), emblems=()), level=at) for names, at in before)
        s.now.rounds[-1].board.emblems = worn
        return Smeech(planner).look(replace(s.now, bench=tuple(bench), rounds=(*rounds, *s.now.rounds)), s.routes, None, eager)

    return make


def test_one_level_before_and_at_the_level(ask):
    """8 级先说要留谁，9 级说换谁、什么时候换，换下来的留着。"""
    early, now = ask("5-1", 8), ask("5-1", 9)
    assert early.text == "首选最后常上 史密奇：9 级时场上开 9 个羁绊才解锁。到时候临时换下 梅尔，换上 凯南（1 费）、约里克（4 费，也可以是 布隆、古拉加斯），先把人留着"
    assert now.text == ("临时换下 梅尔，换上 凯南（1 费）、约里克（4 费，也可以是 布隆、蔚），场上就开 9 个羁绊，能解锁 史密奇。"       # 商店里谁多见，照等级来
                        "最好赶在打野怪的 5-7；换下来的先留着，再留 7 块买他")
    assert early.units == now.units == units("Kennen Yorick") and not (early.ready or now.ready)
    assert "这回合打野怪，正好换" in ask("5-7", 9).text


def test_who_is_at_hand(ask):
    """手里有的不用买；商店里正好有换成他也行的，就说他。"""
    text = ask("5-1", 9, copies={"Taric": 1}, shop="Kennen Olaf").text
    assert "凯南（商店里有）" in text and "塔里克（手里有）" in text
    assert "换上 凯南（1 费）、奥拉夫（商店里有）" in ask("5-1", 9, shop="Olaf").text


def test_enough_already(ask):
    """开够了：9 级时先别换人；8 级时说升了级就能解锁。以前有一回合开够过，早该解锁了，不再提。"""
    ready = ask("5-2", 9, WIDE)
    assert ready.ready and ready.text == "场上开着 9 个羁绊，够解锁 史密奇 了：先别换人，留 7 块，下一次商店里就有他"
    assert ask("5-2", 8, WIDE).text == "首选最后常上 史密奇：场上已经开着 9 个羁绊，升到 9 级就能解锁他，先别拆"
    assert ask("5-3", 9, before=[(WIDE, 9)]) is None and ask("5-3", 9, WIDE, before=[(WIDE, 9)]) is None
    assert ask("5-3", 9, before=[(WIDE, 8)]) is not None                                               # 那时候等级不够


def test_an_emblem_counts_as_one_more(ask):
    """戴着的、装备栏里的纹章都算一个人：换得更少。还没戴上的写要戴上哪个。"""
    trait, item = "DA_Bodyguard19", "DA_Bodyguard19_Emblem"
    worn, loose, no_use = ask("5-1", 9, worn=(trait,)), ask("5-1", 9, bench=(item,)), ask("5-1", 9, bench=("DA_KDA19_Emblem",))
    assert worn.units == loose.units == units("Annie") and no_use.units == ask("5-1", 9).units == units("Kennen Yorick")
    assert worn.text.startswith("临时换上 安妮（2 费），场上就开 9 个") and loose.text.startswith("临时换上 安妮（2 费），戴上 护卫纹章，场上就开 9 个")
    assert "纹章" not in no_use.text


def test_told_early_when_asked_for(ask):
    """打开了“另外推荐”的，三阶段起就说到 9 级临时上哪几个、还差谁、备战席上谁先别卖，首选带不带他都说。"""
    on = "Thresh Jhin Galio KSante Lucian Ekko"
    early = ask("3-5", 6, on, eager=True, copies={"Senna": 1}, shop="Kennen")
    assert early.text == "到 9 级先临时上这 9 个，开 9 个羁绊解锁他，再换回来：还差 布隆（3 费，也可以是 古拉加斯、拉克丝）、凯南（商店里有）。赛娜 先别卖"
    assert early.units == units("Braum Kennen") and set(early.team) == set(units(f"{on} Senna Braum Kennen")) and not early.ready
    assert ask("2-7", 6, on, eager=True) is None and ask("3-5", 6, on) is None and ask("3-5", 6, on, eager=True, health=8) is None
    assert ask("3-7", 7, on, eager=True, routes=[DRAVEN], copies={"Senna": 1}).text.startswith("到 9 级先临时上这 9 个")        # 首选最后不带他
    assert ask("4-2", 7, on, eager=True, sealed=()).text == ask("4-2", 7, on, eager=True).text             # 从半路看起的：不到 9 级，一定还没解锁
    assert ask("5-1", 9, eager=True).text == ask("5-1", 9).text and ask("5-2", 8, WIDE, eager=True).text.startswith("场上已经开着 9 个羁绊，升到 9 级")


def test_not_while_it_is_out_of_reach(ask):
    """还差的人太多，或者首选停在低等级搜牌、到不了 9 级：先不说。首选常带他的，值得专门去凑，差得多一点也说。"""
    few, on = "Thresh Jhin Lucian Galio Sett Taric", "Thresh Jhin Galio KSante Lucian Ekko"                # 差 4 个；差 3 个
    lacks = lambda stage, level, board, **more: len(x.units) if (x := ask(stage, level, board, eager=True, **more)) else None  # noqa: E731
    assert lacks("3-5", 6, few) is None and lacks("3-5", 6, on) == lacks("3-7", 7, on) == lacks("4-3", 8, on) == 3
    other = lambda stage, level, board=on: lacks(stage, level, board, routes=[DRAVEN])  # noqa: E731
    assert other("3-5", 6) == other("5-1", 9) == 3 and other("3-7", 7) is None                            # 6 级后面还会多出三个位置
    assert other("3-7", 7, f"{on} Senna") == other("4-1", 8, f"{on} Senna") == 2 and other("4-1", 7, f"{on} Senna") is None


def test_dear_ones_are_not_counted_on_early(ask):
    """5 费的 8 级以前几乎见不到：靠他才凑得齐的先不说，也不写“也可以是”他；手里已经有的照样算。"""
    look = lambda level, *more: ask("3-5", level, "Senna Briar Yone Jhin Lux Galio Ziggs", eager=True, copies=dict.fromkeys(("KSante", "Nasus", *more), 1))  # noqa: E731
    assert look(7) is None and unit("Zeri") in look(8).units and "泽丽（5 费）" in look(8).text
    assert unit("Zeri") in look(7, "Zeri").team and len(look(7, "Zeri").units) == 2


def test_nobody_about_to_be_sold_is_counted_on(planner):  # noqa: F811
    """“交装备”叫人卖掉的，不算在 9 级要上的里面，也不叫人再买回来；接过装备的一定在场上。"""
    s = scene(planner, "3-5", on="Thresh Jhin Galio KSante Lucian Ekko", routes=[THRESH], sealed=(SMEECH,), level=6, health=60, copies={"Senna": 1, "Vladimir": 1})
    stand = Stand(unit("Vladimir"), unit("KSante"), s.now.board, heirs=((unit("Jhin"), unit("Vladimir")),))
    look = lambda stand: Smeech(planner).look(s.now, s.routes, stand, eager=True)  # noqa: E731
    plain, passed = look(replace(stand, carry=unit("Jhin"), heirs=())), look(stand)
    assert unit("Jhin") in plain.team and unit("Vladimir") not in plain.team
    assert unit("Vladimir") in passed.team and unit("Jhin") not in passed.team and "烬" not in passed.text


def test_who_else_will_do_is_said_once(planner):  # noqa: F811
    """一个人能顶还差的好几个里随便哪个：只写在最贵的那个后面，写两遍像是一个顶两个。"""
    team = Team(units("Ezreal Jhin Braum"), units("Ezreal Jhin Braum"), (), {unit("Ezreal"): units("Neeko"), unit("Jhin"): units("Neeko Lucian"), unit("Braum"): units("Lucian Lux Annie Olaf")})
    said = lambda *shop: Smeech(planner)._others(SimpleNamespace(shop=units(" ".join(shop))), team)  # noqa: E731
    assert said() == {unit("Jhin"): [*units("Neeko Lucian")], unit("Braum"): [*units("Lux Annie")], unit("Ezreal"): []}
    assert said("Jhin")[unit("Ezreal")] == [unit("Neeko")]                                            # 商店里有的，不用换


def test_an_emblem_worth_crafting(ask):
    """散件合得出、能省一个人的纹章，说合哪个；省不了人的不说。"""
    parts = ("DA_Component_FryingPan", "DA_Component_ChainVest")
    text = ask("5-1", 9, eager=True, bench=parts).text
    assert text.startswith("临时换上 安妮（2 费），合 护卫纹章，场上就开 9 个羁绊") and "纹章" not in ask("5-1", 9, bench=parts).text
    assert "纹章" not in ask("5-1", 9, eager=True, bench=("DA_Component_NeedlesslyLargeRod", "DA_Component_Spatula")).text


def test_when_not_to_talk_about_it(ask, planner):  # noqa: F811
    assert ask("4-5", 7) is None and ask("5-1", 9, sealed=()) is None                                 # 差得远；已经解锁了
    assert ask("5-1", 9, "Draven Braum Olaf Illaoi Kaisa Vayne Swain", routes=[DRAVEN]) is None        # 首选最后不带他
    assert ask("5-1", 9, health=20) is ask("5-1", 8, health=20) is None                               # 血不多了，只在打野怪的回合换
    assert "正好换" in ask("5-7", 9, health=20).text
    assert ask("5-1", 9, "Thresh Jhin Olaf") is None                                                   # 补三个人也凑不够
    gone = {**planner.snap.units, SMEECH: dataclasses.replace(planner.snap.units[SMEECH], unlock="")}
    s = scene(planner, "5-1", on=BOARD, routes=[THRESH], sealed=[SMEECH], level=9)
    other = Planner(dataclasses.replace(planner.snap, units=gone), {})
    assert Smeech(other).look(s.now, s.routes, None) is None                                           # 条件改了，认不出要几个


def test_the_way_is_worked_out_once(ask, planner, monkeypatch):  # noqa: F811
    """一秒看好几眼：场上、手里没变，不重算。"""
    s = scene(planner, "5-1", on=BOARD, routes=[THRESH], sealed=[SMEECH], level=9)
    smeech = Smeech(planner)
    calls, real = [], smeech.opener.team
    monkeypatch.setattr(smeech.opener, "team", lambda *a, **k: calls.append(1) or real(*a, **k))
    first = smeech.look(s.now, s.routes, None)
    assert smeech.look(replace(s.now, last={**s.now.last, "gold": 7}), s.routes, None) == first and calls == [1]
    smeech.look(replace(s.now, hand=replace(s.now.hand, copies={**s.now.hand.copies, unit("Olaf"): 1})), s.routes, None)
    assert calls == [1, 1]


def a_game(zh, table) -> Log:  # noqa: F811
    """5-1 换上凯南、奥拉夫，正好开够 9 个。"""
    log = Log(zh, table)(0, bar=True, stage="2-1", level=4, health=[100, 1], gold=9).shop(1, "Thresh Jhin Vladimir Annie Taric", 9).board(3, "Nasus KSante")
    return log(40, stage="4-6", level=9, health=[70, 2], gold=20).board(43, BOARD)(80, stage="5-1").shop(81, "Mel Olaf Sett Olaf Sett", 20).board(84, WIDE)


def test_the_exam_reads_these_tips_too(planner, zh, table):  # noqa: F811
    """要解锁的人在第一个，换上来的在后面。拿录像考的时候说了“先别换人”（没有要换上来的），也考得下去。"""
    s = scene(planner, "5-1", on=BOARD, routes=[THRESH], sealed=[SMEECH], level=9)
    assert [t.units for t in T.widening(replace(s, nine=Nine("换谁", units("Annie Taric"))))] == [(SMEECH, *units("Annie Taric"))]
    log = a_game(zh, table)(100, gold=21)
    game = build(log.rows, zh, table, 100)[0]
    coach = Coach(planner)
    (paper,) = asif.play(game, stocks(game, zh), zh.comp(THRESH), {}, log.rows, [coach], 1.0)
    assert not paper.wrong and any("史密奇" in t.text for t in coach.look(100).tips)


def test_the_tip_and_the_board_do_not_contradict(planner, zh, table):  # noqa: F811
    """场上开够 9 个以后，换谁上场先收起来，等他解锁；他来过商店了，就照平时的说。"""
    s = scene(planner, "5-1", on=BOARD, routes=[THRESH], sealed=[SMEECH], level=9)
    assert said(T.widening, replace(s, nine=Nine("换谁"))) == ["换谁"] and said(T.widening, s) == []
    log = a_game(zh, table)

    def look(t: float):
        coach = Coach(planner)
        for reading in log.rows:
            if reading.t <= t:
                coach.feed(reading)
        return coach.look(t)

    view = look(90)
    worn = view.now.rounds[-1].board.emblems
    assert SMEECH in view.now.hand.sealed and view.pick.comp.id == THRESH and len(wide.active(planner.snap, view.now.board, worn)) == 9
    assert [t.text for t in view.tips if "史密奇" in t.text] == ["场上开着 9 个羁绊，够解锁 史密奇 了：先别换人，留 7 块，下一次商店里就有他"]
    assert view.stand.swap is None and view.stand.units == view.now.board and not view.stand.better
    log(120, stage="5-2").shop(121, "Smeech Mel Sett Olaf Sett", 20)
    assert [t.text for t in look(125).tips][:1] == ["史密奇（7 费）：首选用得上"]
    log.shop(126, "- Mel Sett Olaf Sett", 13)
    assert SMEECH in look(130).stand.swap.into                                                         # 买到手了，照平时的说换谁
