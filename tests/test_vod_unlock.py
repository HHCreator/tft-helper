"""录像识别：为了解锁一个英雄临时上的人，来和走不算大变阵。"""

from __future__ import annotations

from dataclasses import replace

import pytest

from test_vod_game import Log
from vod_fake import en, table, units, zh  # noqa: F401 — zh / en / table 是 fixture
from tft_helper.vod import digest as D
from tft_helper.vod import summary as S
from tft_helper.vod.board import BoardGuess
from tft_helper.vod.detail import story
from tft_helper.vod.game import Game, Offer, Round, ShopEvent, build, to_dict
from tft_helper.vod.report import render, text
from tft_helper.vod.unlock import Errand, errand_text, errands, first_seen, lately

ZAC, ANNIE, TARIC, YORICK, GRAGAS = units("Zac Annie Taric Yorick Gragas")
HOME = "Olaf Nasus Sett Kennen Jhin Mel"           # 平时的阵容


def swapped(zh, table, after: str) -> tuple[Game, Log]:
    """扎克要先上 5 个海之歌或者主宰：3-2 换上四个凑条件，3-3 一开始商店里就有扎克，买了他、换成 after，就再没动过。"""
    log = Log(zh, table)(0, stage="3-1", bar=True, level=6, gold=30, health=[90, 2]).board(5, HOME).team(38, HOME)
    log(40, stage="3-2").board(45, "Olaf Nasus Annie Taric Yorick Gragas").team(78, "Olaf Nasus Annie Taric Yorick Gragas")
    log(80, stage="3-3").shop(81, "Zac Ashe Olaf Sett Nasus", 40).shop(90, "- Ashe Olaf Sett Nasus", 36)
    for i, stage in enumerate(("3-3", "3-5", "3-6", "3-7")):
        log(80 + 40 * i, stage=stage).board(95 + 40 * i, after).team(118 + 40 * i, after)
    (game,) = build(log.rows, zh, table, 240.0)
    return game, log


def test_people_fielded_only_to_unlock_someone_are_not_a_big_change(zh, table):
    """上了四个、下了四个，下一回合又换回来：两回合都不算大变阵，另外写明是给谁解锁的。"""
    game, log = swapped(zh, table, "Jhin Mel Zac Olaf Nasus Sett")
    (e,) = game.errands
    assert (e.goal, e.seen) == (ZAC, "3-3") and {(u, "3-2", "3-3") for u in (ANNIE, TARIC, YORICK, GRAGAS)} == set(e.helpers)
    assert {(u, "3-2", "3-3") for u in units("Sett Jhin Mel")} == set(e.aside)                       # 凯南再没回来
    at = {r.stage: r for r in game.rounds}
    assert len(at["3-2"].entered) == len(at["3-2"].left) == len(at["3-3"].entered) == 4 and not any(r.turn for r in game.rounds)

    d = D.digest(game, zh)
    assert d.errands == game.errands and d.turns == ()
    line = next(x for x in D.text(d, zh).splitlines() if "临时上的" in x)
    assert line.startswith("  为解锁 扎克（3-3 见到）临时上的 ") and "3-2 上、3-3 下；让位置的 " in line and line.endswith(" 3-2 下、3-3 回来")
    assert set(line.split("临时上的 ")[1].split(" ")[0].split("、")) == {zh.short_name(u) for u in (ANNIE, TARIC, YORICK, GRAGAS)}
    said = S.summary([replace(d, over=True)] * 2, zh).splitlines()
    assert "为解锁临时上人 2 次（2 局，一共 8 个），来和走都不算进大变阵；最多的是给 扎克 2 次" in said
    assert D.to_dict(d, zh)["errands"] == [line.strip()]

    for stage in ("3-2", "3-3"):                 # 看这一回合的流水账、翻网页时也看得到
        assert line in story(game, stage, log.rows, zh).splitlines()
    assert "临时上的" not in story(game, "3-5", log.rows, zh)
    page = render(game, zh, title="t")
    assert page.count(line.strip()) == 2 and "大变阵" not in page and "大变阵" not in text(game, zh)
    (out,) = to_dict(game, zh)["errands"]
    assert (out["goal"]["id"], out["seen"]) == (ZAC, "3-3") and {x["id"] for x in out["helpers"]} == {ANNIE, TARIC, YORICK, GRAGAS}
    assert {(x["gone"], x["back"]) for x in out["aside"]} == {("3-2", "3-3")}


def test_a_real_change_still_counts(zh, table):
    """除了临时上的，另外又换了三个以上，照样是大变阵。"""
    game, _ = swapped(zh, table, "Jhin Mel Zac Galio KSante Nasus")
    (e,) = game.errands
    assert {u for u, *_ in e.aside} == set(units("Jhin Mel")) and [r.stage for r in game.rounds if r.turn] == ["3-3"]


def played(boards: list[str], *, seen: int, kind: str = "refresh", bought: bool = True) -> Game:
    """一回合一个棋盘，从 3-1 起；第 seen 个回合的商店里头一次有扎克。"""
    rounds: list[Round] = []
    for k, names in enumerate(boards):
        on = units(names)
        r = Round(f"3-{k + 1}", 40.0 * k, 40.0 * k + 40, board=BoardGuess(on, dict.fromkeys(on, 1.0)))
        if rounds:
            before = rounds[-1].board.units
            r.entered, r.left = tuple(u for u in on if u not in before), tuple(u for u in before if u not in on)
        rounds.append(r)
    rounds[seen].offers = [Offer(40.0 * seen + 1, "refresh", units("Ashe Olaf")), Offer(40.0 * seen + 9, kind, units("Zac Sett"))]
    rounds[seen].bought = [ShopEvent(40.0 * seen + 10, "buy", ZAC)] if bought else []
    return Game(rounds)


BASE = "Olaf Nasus Sett Jhin Mel"
WITH = "Olaf Nasus Annie Jhin Mel"                 # 安妮顶替瑟提


@pytest.mark.parametrize("boards, options, expected", [
    ([BASE, WITH, BASE, BASE], {"seen": 2}, ("3-2", "3-3")),                                 # 上来，解锁，撤
    ([BASE, WITH, WITH, WITH, WITH, BASE], {"seen": 2}, ("3-2", "3-6")),                     # 解锁以后第三回合才撤，还算
    ([BASE, WITH, WITH, WITH, WITH, WITH, BASE], {"seen": 2}, None),                         # 再晚就不是为了这个
    ([BASE, WITH, WITH, WITH, WITH, BASE], {"seen": 4}, None),                               # 上来三回合以后才解锁
    ([BASE, WITH, BASE, BASE], {"seen": 2, "bought": False}, None),                          # 解锁了又从来没用过，是碰巧
    ([BASE, BASE, WITH, BASE], {"seen": 2}, None),                                           # 回合一开始就刷出来了：上回合解锁的，这回合上的没帮上忙
    ([BASE, BASE, WITH, BASE], {"seen": 2, "kind": "roll"}, ("3-3", "3-4")),                 # 这回合花钱搜出来的：上了安妮才解锁
    ([BASE, WITH, BASE, BASE], {"seen": 3, "kind": "roll"}, None),                           # 解锁以前就下去了
])
def test_who_counts_as_fielded_for_an_unlock(zh, boards, options, expected):
    found = errands(played(boards, **options), units(boards[-1]), zh)
    came_gone = expected and ((ANNIE, *expected),)
    assert [e.helpers for e in found] == ([came_gone] if expected else [])
    assert [e.aside for e in found] == ([((units("Sett")[0], *expected),)] if expected else [])


def test_someone_who_stays_is_not_temporary(zh):
    """最后还在场上的不算；条件里没写到的人不算。"""
    game = played([BASE, WITH, BASE, BASE], seen=2)
    assert errands(game, units(WITH), zh) == ()
    game = played([BASE, "Olaf Nasus Lux Jhin Mel", BASE, BASE], seen=2)                     # 拉克丝不是海之歌，也不是主宰
    assert errands(game, units(BASE), zh) == ()


def test_the_round_someone_was_unlocked_in(zh):
    """头一次见到是回合开头自动刷的，上一回合就解锁了；花钱搜到的，这回合才解锁。"""
    assert first_seen(played([BASE] * 4, seen=2))[ZAC] == 2
    assert list(lately(played([BASE] * 4, seen=3), ZAC, 3)) == [1, 2]
    assert list(lately(played([BASE] * 4, seen=3, kind="roll"), ZAC, 3)) == [1, 2, 3]
    assert list(lately(played([BASE] * 4, seen=0), ZAC, 0)) == []


def test_errands_in_words(zh):
    """来去的回合不一样的分开写。"""
    e = Errand(ZAC, "3-3", ((ANNIE, "3-1", "3-3"), (TARIC, "3-2", "3-3"), (YORICK, "3-2", "3-3")))
    assert errand_text(e, zh) == "为解锁 扎克（3-3 见到）临时上的 安妮 3-1 上、3-3 下，塔里克、约里克 3-2 上、3-3 下"
    assert e.passing == {(ANNIE, "3-1"), (ANNIE, "3-3"), (TARIC, "3-2"), (TARIC, "3-3"), (YORICK, "3-2"), (YORICK, "3-3")}
