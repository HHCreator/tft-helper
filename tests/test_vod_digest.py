"""录像识别：每局压成几行、多局汇总、整个文件夹成批认、核对拼图。"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from tft_fake import ASHE, DRAVEN, QIYANA, THRESH, details, planner, snap  # noqa: F401 — fixture
from test_vod_game import Log, bench
from vod_fake import FakeVideo, Painter, Script, en, item, pattern, table, units, zh  # noqa: F401 — zh / en / table 是 fixture
from tft_helper.data.models import Augment
from tft_helper.dev.follow import same_line
from tft_helper.dev.routes import Hand
from tft_helper.vod import choice as C
from tft_helper.vod import cli
from tft_helper.vod import digest as D
from tft_helper.vod import hud as H
from tft_helper.vod import summary as S
from tft_helper.vod import truth
from tft_helper.vod.board import BoardGuess
from tft_helper.vod.detail import _before_roll, story
from tft_helper.vod.game import Round, Span, build, likely_comp, position, stage_at
from tft_helper.vod.hud import Hud
from tft_helper.vod.icons import IconFiles
from tft_helper.vod.reader import VERSION, Reading
from tft_helper.vod.sheet import PER_IMAGE, TEAM_AT, TILE_H, TILE_W, choose, moment, sheets, team_moments

EDGE, SWORD, GLOVES, VEST = "DA_InfinityEdge", item("BFSword"), item("SparringGloves"), item("ChainVest")
JAZZ = "Thresh Mel Jhin Galio KSante Nasus"


def played(zh, table, *, final=JAZZ, place=2, start="3-1", copies=3, items="BFSword SparringGloves"):
    """一局的读数：从 start 起每回合 40 秒，前面用小阵容，4-2 起换成 final。3-1 买 copies 张内瑟斯，得到 items。"""
    log = Log(zh, table)(0, bar=True, stage=start, level=6, health=[90, 2])
    log.shop(1, "Nasus Nasus Nasus Ashe Olaf", 40).board(3, "Olaf Taric Nasus Sett Kennen")
    for k in range(copies):
        log.shop(4 + k, " ".join(["-"] * (k + 1) + ["Nasus"] * (2 - k) + ["Ashe", "Olaf"]), 38 - 2 * k)
    log(8, items=bench(items))
    stages = [s for s in ("3-1", "3-2", "3-3", "3-5", "3-6", "3-7", "4-1", "4-2", "4-3", "4-5", "4-6", "4-7", "5-1")]
    for i, stage in enumerate(stages[stages.index(start) + 1:], 1):
        log(40 * i, stage=stage, health=[90 - 2 * i, 3])
        if stage == "4-2":
            log.shop(40 * i + 1, final if len(final.split()) == 5 else " ".join(final.split()[:5]), 50)
            log(40 * i, level=8)
        log.board(40 * i + 5, final if stage >= "4-2" else "Olaf Taric Nasus Sett Kennen")
    end = 40.0 * (len(stages) - stages.index(start))
    log(end - 3, bar=False)(end - 1, result={"place": place})
    return log.rows, end


@pytest.fixture()
def game(zh, table):
    rows, end = played(zh, table)
    return build(rows, zh, table, end)[0]


def test_the_last_rank_seen_is_not_the_final_place(game, zh, table):
    """打完了没看到第几名：写最后一眼排第几，不算进平均名次。"""
    rows, end = played(zh, table)
    (blind,) = build([r for r in rows if r.kind != "result"], zh, table, end + 90)
    seen, unseen = D.digest(game, zh, label="甲"), D.digest(blind, zh, label="乙")
    assert blind.over and D.line(seen, zh).startswith("甲：第 2，") and D.line(unseen, zh).startswith("乙：没看到名次（最后一眼排第 3），")
    assert S.summary([seen, unseen], zh).startswith("2 局，平均第 2.00（1 局没看到名次，不算）")


# ---- 手里有什么 ----------------------------------------------------------------


def test_stock_follows_items_onto_champions_and_back(zh, table):
    """装备栏里没了的散件是带到英雄身上了：先后两个能合的算合成一件；卖了英雄又回来的不算又得到一件。"""
    log = Log(zh, table)(0, bar=True, stage="2-5", level=5)(3, items=bench("BFSword SparringGloves ChainVest"))
    log(10, items=bench("SparringGloves ChainVest"))(20, items=bench("ChainVest"))           # 大剑、拳套先后带上
    log(40, stage="2-6")(50, items=[VEST, EDGE])                                             # 卖了英雄，无尽回到装备栏
    log(80, stage="2-7")(90, items=[VEST])(95, items=[])                                     # 又都带上
    log(120, stage="3-1")(130, items=["DA_Reforger"])(140, items=[])(141, items=["DA_GuinsoosRageblade"])
    log(160, stage="3-2")
    game = build(log.rows, zh, table, 200.0)[0]
    found = [(s.built, s.parts) for s in D.stocks(game, zh)]
    assert found[:4] == [((), ()), ((EDGE,), (VEST,)), ((EDGE,), (VEST,)), ((EDGE,), (VEST,))]
    assert found[4] == (("DA_GuinsoosRageblade",), (VEST,))                                  # 重铸：无尽换成了羊刀


def test_stock_counts_cards_bought_before_the_round(game, zh):
    by_stage = dict(zip((r.stage for r in game.rounds), D.stocks(game, zh)))
    assert by_stage["3-1"].copies == {} and by_stage["3-2"].copies[units("Nasus")[0]] == 3
    assert by_stage["3-2"].copies[units("Olaf")[0]] == 1             # 没见他买过，但在场上
    assert by_stage["3-2"].parts == tuple(sorted((SWORD, GLOVES)))


# ---- 一局 ----------------------------------------------------------------------


def test_one_game_in_a_few_lines(game, zh, planner):
    d = D.digest(game, zh, planner, "对局 1")
    assert (d.place, d.comp, d.hits, d.size, d.settled, d.last) == (2, THRESH, 6, 6, "4-2", "5-1")
    assert [p.stage for p in d.points] == ["3-2", "3-5", "4-2", "5-1"]
    assert all(p.routes and p.pick for p in d.points) and all(len(p.routes) <= D.SHOWN_ROUTES for p in d.points)
    lines = D.text(d, zh).splitlines()
    assert "第 2" in lines[0] and "古典乐 锤石" in lines[0] and "4-2 起" in lines[0] and len(lines) <= 10
    assert lines[1].startswith("  节奏 4-2 升 8") and "最多有 50 金（4-2）" in lines[1]
    assert "散件" in lines[2] and "内瑟斯 3" in lines[2] and "选路首选" in lines[2]
    assert "选路首选 古典乐 锤石（锤石 还没解锁）：" in lines[2] and D.point_text(d.points[-1], d.comp, zh).count("还没解锁") == 0
    assert len(D.line(d, zh)) < 100
    plain = json.loads(json.dumps(D.to_dict(d, zh), ensure_ascii=False))
    assert plain["comp"]["name"] == "古典乐 锤石" and plain["points"][0]["copies"]["内瑟斯"] == 3


def test_a_carry_he_never_unlocked_is_not_the_better_route(zh, table, planner):
    """锤石一次都没在商店里出现过，就是没解锁：到了 4-2 不能说选路首选是古典乐 锤石。四费两张也写出来。"""
    rows, end = played(zh, table, final="Olaf Taric Nasus Mel Jhin Galio")
    d = D.digest(build(rows, zh, table, end)[0], zh, planner)
    at = {p.stage: p for p in d.points}
    assert at["3-5"].locked == tuple(units("Thresh")) and at["3-5"].sealed == ()          # 还没到 4-2，来得及去解锁
    assert at["4-2"].sealed == (THRESH,) and at["4-2"].pick != THRESH and at["4-2"].locked == ()
    assert D.point_text(at["4-2"], d.comp, zh).endswith("｜选路：装备只接得上 古典乐 锤石，可是还没解锁")
    assert [c["name"] for c in D.to_dict(d, zh)["points"][2]["sealed"]] == ["古典乐 锤石"]
    two = replace(at["3-2"], stock=replace(at["4-2"].stock, copies={units("Jhin")[0]: 2, units("Nasus")[0]: 2}), sealed=(ASHE,))
    assert D.point_text(two, THRESH, zh).endswith("（主宰 艾希 还没解锁，不算）")
    assert D.hand_text(two, zh).endswith("｜烬 2")                    # 内瑟斯是二费，两张不写


def test_augment_choices_are_compared_with_the_tier_list(zh, table):
    """每次三选一写明没选哪几张、各是什么档位；汇总数一数选了最高档的有几次。"""
    log = Log(zh, table)(0, bar=True, stage="2-1", level=4).board(3, "Olaf Taric Nasus Sett")
    log(5, choice={"kind": "augment", "cards": ["DA_BeltSmith1", "DA_FourFourTime", "DA_OneTwosThree"]})
    log(9, choice={"kind": "augment", "cards": ["DA_BeltSmith1", "DA_TheDrop", "DA_OneTwosThree"]})(12, choice=None)
    log(13, augments=[["DA_TheDrop"]])(40, stage="3-2").board(43, "Olaf Taric Nasus Sett")
    log(45, choice={"kind": "augment", "cards": ["DA_AllThatShimmers", "DA_ClearMind", "DA_HeartOfSteel"]})(50, choice=None)
    log(51, augments=[["DA_TheDrop"], ["DA_ClearMind"]])(80, stage="4-2")
    log(85, choice={"kind": "augment", "cards": ["DA_Cloning", "DA_RadiantRelic", "DA_TheTraitTree"]})(90, choice=None)
    d = D.digest(build(log.rows, zh, table, 120.0)[0], zh)
    assert "  三选一 2-1 选 Drop S，没选 带之工匠 A、一二二三 C，换了 1 张；3-2 选 清晰头脑 C，没选 闪若金鳞 S、心之钢 B；" in D.text(d, zh)
    assert "4-2 没看清选了哪张：克隆 B、光明圣物 B、羁绊树 S" in D.text(d, zh)
    assert S._picked([d, d], zh) == ["三选一里档位有高有低的 4 次，选了最高档的 2 次（随便选大约 1 次；档位是 MetaTFT 现在的）"]
    assert S._picked([replace(d, picks=())], zh) == []
    assert S._sorted([d] * 9, zh) == ["三选一爱选哪一类（选了几次/随便选大约几次）：2-1 装备 0/3、钱和牌 0/3、战斗 9/3、羁绊 0/0；"
                                      "3-2 装备 0/6、钱和牌 9/3、战斗 0/0、羁绊 0/0"]
    assert S._sorted([d] * 7, zh) == [] and S._sorted([d] * 9, zh)[0] in S.summary([replace(d, last="5-1")] * 9, zh)
    assert D.to_dict(d, zh)["picks"][0] == {"stage": "2-1", "kind": "augment", "cards": ["带之工匠", "Drop", "一二二三"], "picked": "Drop", "rerolls": 1}


def test_settling_without_a_big_turn_is_written_too(zh, table):
    """一个一个换上来的，没有大变阵：也写明是哪回合定下来的、那时刚发生了什么。"""
    boards = "Olaf Sett Nasus Taric", "Olaf Jhin Mel Nasus Taric", "Thresh Jhin Mel Nasus Galio"
    log = Log(zh, table)(0, bar=True, stage="3-1", level=4, gold=30, health=[80, 3]).board(3, boards[0])
    log(40, stage="3-2", level=5, gold=12).board(45, boards[1]).team(75, boards[1])
    log(80, stage="3-3").board(85, boards[2]).team(114, boards[2])(117, bar=False)(119, result={"place": 4})
    d = D.digest(build(log.rows, zh, table, 120.0)[0], zh)
    assert (d.settled, d.landed.stage, d.turns) == ("3-2", "3-2", ())
    assert "  3-2 定下来（5 级 12 金 80 血）上 烬、梅尔，下 瑟提｜升 5" in D.text(d, zh) and D.to_dict(d, zh)["landed"] == "升 5"

    # 一开始录就在走的，不知道是哪回合定下来的
    d = D.digest(build([r for r in log.rows if r.t >= 40], zh, table, 120.0)[0], zh)
    assert d.settled == d.first == "3-2" and "定下来" not in D.text(d, zh)


def test_one_odd_round_is_not_a_change_of_mind(zh, table):
    """从哪回合起一直在走：中间只断一回合不算换过路，断两回合就从后面重新算；场上才两三个人、碰巧有一半的不算。"""
    mine, other = units("Thresh Jhin Mel Galio KSante Nasus"), units("Olaf Taric Sett Kennen Annie Zac")

    def since(*boards):
        return D.settled_at([Round(f"{2 + k // 7}-{k % 7 + 1}", 40.0 * k, 40.0 * k + 40, board=b and BoardGuess(tuple(b), {})) for k, b in enumerate(boards)], mine)

    assert since(mine[:1], mine[:3], other, mine[:4], None, mine) == "2-2" and since(mine[:3], other, other, mine) == "2-4"
    assert since(mine[:2], [*mine[:2], *other[:2]], [*mine[:3], *other[:3]], mine) == "2-3" and since(mine, mine, other) == "" == since(other, None)


def test_summary_says_what_is_usual(zh, table, planner):
    """每级哪回合升、定阵点上手里有什么，都取中位数；一局没看到的不算进去。"""
    rows, end = played(zh, table)
    d = D.digest(build(rows, zh, table, end)[0], zh, planner, "对局 1")
    slow = replace(d, settled="5-1", tempo=D.Tempo((("2-5", 5), ("3-2", 6), ("4-1", 8))),
                   points=tuple(replace(p, level=5, gold=None, health=70) for p in d.points[:1]))
    said = S.summary([d, d, slow], zh, planner)
    assert "升级（中位数）：2-5 升 5（1 局）、3-2 升 6（1 局）、4-1 升 7（1 局）、4-2 升 8" in said     # 一上来就是 6 级的，不知道哪回合升的
    assert "  3-2 6 级 34 金 88 血，成装 0 件、散件 2 件，场上的人 20% 留到最后，最后的阵容已经在走的 0/3 局" in said       # 五个里只有内瑟斯
    assert "  4-2 8 级 50 金 76 血，成装 0 件、散件 2 件，场上的人 100% 留到最后，最后的阵容已经在走的 2/2 局" in said


def test_summary_says_where_the_gold_went(game, zh):
    """搜牌的钱花在几级；一回合搜五次以上的，手里有多少金币、搜到剩多少。"""
    d = D.digest(game, zh)
    rolled = replace(d, tempo=D.Tempo(rolls=(D.Rolls("3-2", 2, 6, 50, 46, 90), D.Rolls("4-1", 8, 7, 62, 20, 70), D.Rolls("4-2", 10, 8, 54, 10, 60))))
    said = S.summary([rolled], zh).splitlines()
    assert "搜牌花在几级：6 级 10%、7 级 40%、8 级 50%。一回合搜 5 次以上的有 2 个回合：中位从 58 金搜到剩 15 金，65 血；4-1 1 个、4-2 1 个" in said
    assert not any("搜牌花在几级" in line for line in S.summary([d], zh).splitlines())


def test_summary_compares_health_and_timing_with_the_place(zh, table, planner):
    """血多的一半和血少的一半最后各第几；定下来比该定的回合早还是晚。局数太少时不分两半。"""
    rows, end = played(zh, table)
    d = D.digest(build(rows, zh, table, end)[0], zh, planner)                                  # 古典乐 锤石：8 级大搜，4-2 到 5-1 定
    healthy = [replace(d, place=k % 2 + 1, settled="3-2") for k in range(4)]
    hurt = [replace(d, place=5 + k % 2, points=tuple(replace(p, health=40) for p in d.points)) for k in range(4)]
    said = S.summary([*healthy, *hurt], zh, planner)
    assert "血量和名次：3-2 血比 40 多的 4 局平均第 1.50，别的 4 局第 5.50；" in said
    rich = [replace(d, points=tuple(replace(p, gold=60 if k < 3 else 20) for p in d.points)) for k, d in enumerate([*healthy, *hurt][:8])]
    assert "金币和名次：3-2 金比 20 多的 3 局平均第 " in S.summary(rich, zh, planner) and "金币和名次" not in S.summary(rich[:7], zh, planner)
    assert "定下来的回合和选路里这类阵容该定的回合比：早 4 局（平均第 1.50）、正好 4 局（平均第 5.50）" in said
    assert d.carry == (units("Jhin")[0], 0, 1) and "，4-2 起就在走（那回合 烬 从 0 张到 1 张）" in D.line(d, zh)     # 要追两星的是烬
    assert "定下来那回合，主 C 手里（中位数）：4 费 0 张到 1 张（8 局）" in said and D.to_dict(d, zh)["carry"] == ["烬", 0, 1]
    assert "主 C 几费、哪回合定下来，最后平均第几：4 费 3-2 到 3-7 4 局第 1.50、4-1 以后 4 局第 5.50" in said
    assert "血量和名次" not in S.summary(healthy, zh, planner) and "该定的回合" not in S.summary(hurt, zh)


def test_several_players_get_a_line_each(game, zh):
    d = D.digest(game, zh)
    said = S.summary([replace(d, player="甲"), replace(d, player="甲", place=5), replace(d, player="乙", place=1)], zh).splitlines()
    at = said.index("2 位选手（名次是平均，别的是中位数）：")
    assert said[at + 1] == "  甲：2 局，平均第 3.50，4-2 8 级 50 金 76 血，4-2 升 8，4-2 定下来，一局搜 0 次、大变阵 1 次"
    assert said[at + 2].startswith("  乙：1 局，平均第 1.00，")
    assert not any("位选手" in line for line in S.summary([replace(d, player="甲")] * 2, zh).splitlines())


def test_a_table_with_a_line_for_each_whole_game(game, zh, planner):
    d = D.digest(game, zh, planner, "甲 P01")
    blind = replace(d, label="甲 P02", place=None, comp="", settled="", carry=None, tempo=D.Tempo(), points=d.points[:1])
    said = S.table([d, blind, replace(d, first="4-1")], zh).splitlines()                    # 第三局只录到半局
    assert said == [
        "局｜名次｜最后的阵容｜定下来｜那回合主 C｜升 6/7/8/9｜搜牌｜大变阵｜3-2 金/血｜3-5 金/血｜4-2 金/血｜5-1 金/血",
        "甲 P01｜2｜古典乐 锤石｜4-2｜烬 0 到 1 张｜4-2/4-2/4-2/没升｜0｜1｜34/88｜34/84｜50/76｜50/66",
        "甲 P02｜?｜?｜?｜?｜没升/没升/没升/没升｜0｜1｜34/88｜没到｜没到｜没到"]


def test_what_pointed_at_the_comp_he_ended_up_with(zh, planner):
    """不管阵容强弱，只看手里的装备、只看关键牌，他最后走的排第几：和别的差不多时平分机会，手里什么都没有时说不上来。"""
    def seen(comp, built=(), **copies):
        hand = Hand(Counter(built), copies={units(u)[0]: n for u, n in copies.items()})
        found = C.leads(C.choice(planner, hand, zh.comp(comp)))
        assert all(x.luck == 0.75 for x in found)                        # 小份数据里一共四条路
        return [(x.name, x.rank, x.ties, x.hit) for x in found]

    assert seen(DRAVEN, [EDGE], Draven=5) == [("装备", 1, 1, 1.0), ("关键牌", 1, 1, 1.0)]
    assert seen(THRESH, [EDGE], Draven=5) == [("装备", 2, 2, 1.0), ("关键牌", 2, 3, 0.667)]       # 一张关键牌都没有，和另外两条一样
    assert seen(QIYANA, [EDGE]) == [("装备", 4, 1, 0.0)] and seen(QIYANA, [EDGE], Qiyana=2)[1:] == [("关键牌", 1, 1, 1.0)]
    assert seen(THRESH) == [] and C.leads(C.choice(planner, Hand(), zh.comps[-1])) == ()                     # 没有详情的阵容算不了


def test_old_recordings_still_show_what_he_followed(zh, table, planner):
    """旧版本的录像不和选路比，但是他跟着什么定的照样看得出来：只算定下来以前的。"""
    rows, end = played(zh, table)
    d = D.digest(build(rows, zh, table, end)[0], zh, planner, "对局 1", old="2026-12-10")
    text = D.text(d, zh)
    assert "选路首选" not in text and text.count("｜他最后走的只看装备排第 2（2 条差不多）") == 4
    said = S.summary([d, d], zh, planner)
    assert "他最后走的能排进前 3 的机会：只看装备 3-2 100%（2 局）、3-5 100%（2 局）、4-2 100%（2 局）；碰运气是 75%" in said      # 4-2 起就在走，5-1 不算
    assert D.to_dict(d, zh)["points"][0]["leads"] == [{"name": "装备", "rank": 2, "ties": 2, "hit": 1.0, "luck": 0.75}]


def test_the_tool_checks_itself_with_the_damage_numbers(zh, table):
    """伤害统计里的头像和羁绊栏是分开认的：对得上几回合，就知道这局认得准不准，不用一帧帧翻。"""
    rows, end = played(zh, table)
    seen = Log(zh, table)
    for k in range(8):
        seen.team(40.0 * k + 38, "Olaf Taric" if k < 7 else "Jhin Olaf")
    d = D.digest(build([*rows, *seen.rows], zh, table, end)[0], zh)
    assert d.faces == (8, 7) and "4-2" in d.unsure                       # 4-2 场上没有奥拉夫，头像认错了
    assert "  自查 8 回合看到了伤害统计里的英雄，7 回合和羁绊栏对得上" in D.text(d, zh).splitlines()
    assert S.summary([d, d], zh).endswith("自查：16 回合看到了伤害统计里的英雄，和羁绊栏对得上 88%")
    assert D.to_dict(d, zh)["faces"] == [8, 7]


def test_games_with_a_record_are_checked_against_it(zh, table):
    """旁边有 MetaTFT 的记录：名次、等级、最后的棋盘自动核对，不对的写清楚。文件里带着下一局开头的，比打得久的那局。"""
    rows, end = played(zh, table)
    after = Log(zh, table)(end + 60, stage="1-1", bar=True, level=1, health=[100, 1])(end + 90, stage="1-2")
    games = build([*rows, *after.rows], zh, table, end + 120)
    games[0].final_items = (EDGE, SWORD)
    thresh, mel, jhin, galio, ksante, nasus = units(JAZZ)
    ziggs = units("Ziggs")[0]
    real = {"place": 2, "level": 9, "last_round": "5-1", "augments": None, "units": [
        {"id": thresh, "stars": 1, "items": [f"{EDGE}Radiant"]}, {"id": mel, "stars": 1}, {"id": jhin, "stars": 2, "items": ["DA_GiantSlayer"]},
        {"id": galio}, {"id": nasus, "stars": games[0].rounds[-1].stars[nasus]}, {"id": ziggs, "stars": 1}, {"id": "DA_训练假人", "stars": 1}]}
    game, checks = truth.compare(games, real, zh)
    assert len(games) == 2 and game is games[0]
    assert truth.text(checks) == (
        "名次 1/1 等级 0/1 最后一回合 1/1 英雄 5/6 星级 3/4 装备 1/2｜等级 认成 8，其实是 9；英雄 漏 吉格斯，多 奎桑提；星级 烬 认成 1 星，其实 2 星；"
        f"装备 漏 {zh.name('DA_GiantSlayer')}，多 {zh.name(SWORD)}")
    d = replace(D.digest(game, zh), checks=checks)
    assert "  和 MetaTFT 的记录比 名次 1/1 " in D.text(d, zh) and D.to_dict(d, zh)["checks"][1]["wrong"] == "认成 8，其实是 9"
    assert "和 MetaTFT 的记录比了 2 局：名次 2/2，等级 0/2，最后一回合 2/2，英雄 10/12，星级 6/8，装备 2/4" in S.summary([d, d], zh)


def test_what_the_result_page_did_not_show_comes_from_the_record(zh, table):
    """结算页一闪就关了，没看清：比的时候照实写没看到，比完名次、最后谁带什么都用记录里的。"""
    rows, end = played(zh, table)
    game = build([r for r in rows if r.kind != "result"], zh, table, end)[0]
    assert game.place is None and not game.final
    jhin, mel = units("Jhin Mel")
    real = {"place": 4, "units": [{"id": mel, "stars": 1, "items": []}, {"id": jhin, "stars": 2, "items": [f"{EDGE}Radiant", SWORD, SWORD]}, {"id": jhin, "stars": 1}]}
    game, checks = truth.compare([game], real, zh)
    assert truth.text(checks).startswith("名次 0/1 英雄 2/2 ") and "名次 没看到，其实是 4" in truth.text(checks) and "装备" not in truth.text(checks)
    truth.fill(game, real, zh)
    assert (game.place, game.over, game.final, game.carriers) == (4, True, (jhin, mel), (jhin,))
    assert game.final_board == ((jhin, 2, (f"{EDGE}Radiant", SWORD, SWORD)), (jhin, 1, ()), (mel, 1, ())) and game.final_items == (EDGE, SWORD, SWORD)
    said = D.text(replace(D.digest(game, zh), checks=checks), zh)
    assert "没看到最后第几名" not in said and f"  记录里最后的棋盘 烬 2 星（{zh.name(f'{EDGE}Radiant')}、" in said


def test_without_route_data_the_digest_still_works(game, zh):
    d = D.digest(game, zh, None, "对局")
    assert d.comp == THRESH and all(not p.routes and not p.verdict for p in d.points)
    assert "和选路一样" not in S.summary([d], zh)


def test_verdict_allows_a_route_that_is_as_good(zh):
    comps = {i: zh.comp(i) for i in (ASHE, QIYANA, DRAVEN, THRESH)}
    routes = tuple(SimpleNamespace(comp=comps[i], place=place) for i, place in ((ASHE, 3.9), (QIYANA, 4.1), (DRAVEN, 4.4)))
    advice = SimpleNamespace(routes=routes, pick=routes[0])
    blank = D.Point("3-2", 6, 40, 80, D.Stock(), "")
    found = {i: D.judge(blank, advice, comp) for i, comp in comps.items()}
    assert {i: (p.verdict, p.went, p.listed) for i, p in found.items()} == {
        ASHE: ("same", 3.9, True), QIYANA: ("near", 4.1, True), DRAVEN: ("other", 4.4, True), THRESH: ("other", None, False)}
    twin = replace(comps[ASHE], id="另一个编号", units=comps[ASHE].units[:3])       # MetaTFT 把同一套牌拆成了两个
    assert D.judge(blank, advice, twin).verdict == "same" and D.judge(blank, advice, None).verdict == ""


def test_the_carry_decides_which_line_it_is(zh, table):
    """前排和挂件都一样时，看装备给了谁：主 C 不在场上的阵容不算。"""
    base = zh.comp(DRAVEN)
    draven, *front = base.units
    jhin = units("Jhin")[0]
    other = replace(base, id="别的", units=(jhin, *front), carries=(jhin,), name_ids=("DA_X", jhin))
    both = replace(zh, comps=[*zh.comps, other])
    assert likely_comp([jhin, *front], both)[0] == "别的" and likely_comp(front, both) == ("", 0)
    assert likely_comp([draven, jhin, *front], both, [draven])[0] == DRAVEN
    assert likely_comp([draven, jhin, *front], both, [jhin])[0] == "别的"
    assert not same_line(base, other) and same_line(base, replace(base, id="2", units=base.units[:5]))


def test_tempo_says_when_it_levels_and_rolls(zh, table):
    log = Log(zh, table)(0, stage="2-7", bar=True, level=5, health=[90, 2]).board(5, "Olaf Taric Nasus")
    log.shop(1, "Nasus Ashe Olaf Taric Sett", 30)(40, stage="3-1")(80, stage="3-2")(90, level=6)
    shops = ("Mel Ashe Olaf Taric Sett", "Jhin Galio Lulu Nasus Annie")
    for k in range(5):                           # 82 秒是自动刷新，后面 4 次是花钱搜的
        log.shop(82 + 4 * k, shops[k % 2], 40 - 2 * k)
    game = build(log.rows, zh, table, 120.0)[0]
    t = D.tempo(game)
    assert t.levels == (("3-2", 6),) and t.reached(6) == "3-2" and t.reached(7) == ""      # 一开始就是 5 级，不知道哪回合升的
    assert t.rolls == (D.Rolls("3-2", 4, level=6, gold=40, left=32, health=90),) and t.richest == ("3-2", 40)
    assert D.tempo_text(t) == "3-2 升 6，一共搜 4 次（3-2 4 次），最多有 40 金（3-2）"
    assert D.tempo_text(D.Tempo()) == ""
    assert [stage_at(position(s)) for s in ("1-1", "1-4", "2-1", "2-7", "3-1", "6-3")] == ["1-1", "1-4", "2-1", "2-7", "3-1", "6-3"]


def test_a_big_change_says_what_just_happened(game, zh, table):
    """只写上一个棋盘定下来以后的事：4-2 升 8 换成最后的阵容；3-1 备战时得到的拳套，3-1 就用上了，不算 3-2 变阵的原因。"""
    d = D.digest(game, zh, None, "对局")
    (turn,) = d.turns
    assert (turn.stage, turn.leveled, turn.after) == ("4-2", 8, THRESH) and turn.items == ()
    assert set(turn.entered) >= set(units("Mel Jhin Galio")) and "升级" in turn.reasons
    said = D.turn_text(turn, zh)
    assert said.startswith("4-2 大变阵 ") and "→ 古典乐 锤石（8 级 50 金 76 血）上 " in said and said.endswith("｜升 8，锤石 刚解锁")
    assert "  " + said in D.text(d, zh).splitlines()
    assert "大变阵 1 次：升级 1 次，刚解锁、凑解锁条件 1 次；回合 4-2 1 次" in S.summary([d], zh)

    log = Log(zh, table)(0, stage="3-1", bar=True, level=6, health=[90, 2]).board(5, "Olaf Taric Nasus Sett Kennen")
    for k in range(3):
        log.shop(1 + 3 * k, " ".join(["-"] * k + ["Jhin"] * (3 - k) + ["Ashe", "Olaf"]), 50 - 4 * k)
    log.shop(10, "- - - Ashe Olaf", 38)(20, items=bench("SparringGloves"))(35, items=bench("BFSword SparringGloves")).team(38, "Olaf Taric Nasus Sett Kennen")
    log(40, stage="3-2")(41, choice=None).board(45, "Thresh Mel Jhin Galio KSante Taric").team(78, "Jhin2 Thresh Mel Galio KSante Taric")(80, stage="3-3")
    (turn,) = D.digest(build(log.rows, zh, table, 120.0)[0], zh).turns
    assert turn.stage == "3-2" and not turn.leveled and turn.items == (SWORD,) and turn.ready == tuple(units("Jhin"))
    assert D.why_text(turn, zh) == f"得到 {zh.name(SWORD)}，{zh.short_name(units('Jhin')[0])} 够两星，锤石 刚解锁"
    assert D.turn_text(D.Turn("3-2", None, None, None, "", "", (), (), None, (), (), ()), zh).endswith("没看到升级、海克斯、装备或者两星")


def test_big_changes_are_compared_with_ordinary_rounds(game, zh):
    """几乎每回合都会得到装备：要和没变阵的回合比，才知道是不是它引起的。开头人还没几个的回合不算。"""
    def move(stage: str, big: bool = False, leveled: int | None = None, items: tuple[str, ...] = (), early: bool = False) -> D.Turn:
        return D.Turn(stage, 6, 10, 80, "", "", (), (), leveled, (), items, (), big=big, early=early)

    moves = (move("1-3", early=True, leveled=3), move("2-5", leveled=5), move("3-1", items=(SWORD,)), move("3-2", True, 6, (SWORD,)),
             move("3-3", items=(SWORD,)), move("3-5"), move("4-2", True, 8))
    d = replace(D.digest(game, zh), moves=moves, settled="4-2", first="1-3")
    assert [t.stage for t in d.turns] == ["3-2", "4-2"] and d.landed.stage == "4-2"
    said = S.summary([d], zh).splitlines()
    assert "大变阵 2 次：升级 2 次，刚得到装备 1 次；回合 3-2 1 次、4-2 1 次" in said
    assert "  和没有大变阵的 4 回合比：升级 100% 比 25%，刚选完海克斯 0% 比 0%，刚得到装备 50% 比 50%" in said
    assert "定下来的那回合（1 局）：升级 1 局" in said
    assert D.to_dict(d, zh)["calm"] == [["升级"], ["刚得到装备"], ["刚得到装备"], []]


def test_playing_around_after_winning_is_not_a_change(zh, table):
    """赢定以后把棋盘拆了乱摆：最后的阵容、从哪回合定下来照乱摆以前的算，乱摆的几回合不算变阵。"""
    rows, end = played(zh, table)
    joke = Log(zh, table)
    for i, stage in enumerate(("5-2", "5-3")):
        joke(end + 40 * i, bar=True, stage=stage, health=[40, 1]).board(end + 40 * i + 5, "Olaf Taric Nasus Sett Kennen")
    joke(end + 77, bar=False)(end + 79, result={"place": 1})
    (game,) = build([r for r in rows if r.kind != "result" and r.t < end - 4] + joke.rows, zh, table, end + 80)
    d = D.digest(game, zh)
    assert (d.comp, d.settled, d.until, d.last, d.size) == (THRESH, "4-2", "5-1", "5-3", 6)
    assert [t.stage for t in d.turns] == ["4-2"] and d.fields[-1][0] == "5-1" and game.rounds[-2].turn
    assert D.line(d, zh).startswith("：第 1，到 5-3，最后是 古典乐 锤石（5-1 的棋盘，后面的什么阵容都不像，6 个里对上 6 个），4-2 起就在走")


def test_big_changes_say_what_they_turned_into(zh, table):
    """换成别的路、还是原来那条路、还没成型各几次；换完就是最后那条路的有几次。"""
    move = lambda before, after, on, stayed: D.Turn(  # noqa: E731
        "3-2", 6, 10, 80, before, after, tuple(units(on)), (), None, (), (), (), stayed=stayed)
    rows, end = played(zh, table)
    d = replace(D.digest(build(rows, zh, table, end)[0], zh), comp=THRESH, moves=(
        move("", ASHE, "Ashe Annie Lulu", 2), move(ASHE, THRESH, "Thresh Jhin Nasus Galio", 3), move(THRESH, THRESH, "Mel Galio Lulu", 5)))
    assert S._changed([d], zh) == ("  换成别的路 1 次，还是原来那条路 1 次，换之前或者换完还没成型 1 次；换完就是最后那条路的 2 次。中位上 3 个、留下 3 个")
    assert D.to_dict(d, zh)["turns"][1]["stayed"] == 3
    turn = next(t for t in D.digest(build(rows, zh, table, end)[0], zh).moves if t.stage == "4-2")
    assert (len(turn.entered), turn.stayed) == (5, 1)                      # 上了五个，只留下内瑟斯


def test_how_strong_the_final_comps_are_compared_with_everyone(game, zh, planner):
    """最后的阵容在榜单上是哪一档、几级大搜的，和所有人比；旧版本的录像不算。"""
    comps = [replace(c, tier=tier, share=share) for c, tier, share in zip(zh.comps, "ASSAD", (0.1, 0.1, 0.2, 0.4, 0.2))]
    snap = replace(zh, comps=comps)
    d = D.digest(game, zh, planner)
    assert d.comp == THRESH == comps[0].id
    found = [d, replace(d, comp=comps[1].id, place=5), replace(d, comp=comps[3].id, place=None), replace(d, comp=comps[2].id, old="2026-12-10")]
    tiers, levels = S._strength(found, snap, planner)
    assert tiers == "最后的阵容在榜单上是哪一档（3 局）：S 1 局（33%，所有人里 30%；平均第 5.00）、A 2 局（67%，所有人里 50%；平均第 2.00）"
    assert levels.startswith("  几级大搜：") and "8 级 1 局（33%" in levels
    assert S._strength(found[3:], snap, planner) == [] and len(S._strength(found, snap, None)) == 1


def test_early_items_end_up_on_the_carry_or_not(game, zh, planner):
    """定阵点上已经合好的装备，最后在主 C 身上的、在别人身上的各几成；和最后场上所有的装备比。"""
    d = D.digest(game, zh, planner)
    carry, nasus = d.carry[0], units("Nasus")[0]
    at = {p.stage: p for p in d.points}
    points = tuple(replace(p, stock=replace(p.stock, built=built)) for p, built in (
        (at["3-2"], (EDGE, VEST)), (at["4-2"], (EDGE, EDGE, VEST, SWORD))))
    d = replace(d, points=points, final=((carry, 2, (EDGE, GLOVES)), (nasus, 2, (VEST, EDGE))))
    assert S._worn([d]) == ["已经合好的装备最后在谁身上（1 局）：3-2 的 2 件里主 C 50%、别人 50%；4-2 的 4 件里主 C 25%、别人 50%；"
                            "最后场上所有的装备有 50% 在主 C 身上"]
    assert S._worn([replace(d, final=((nasus, 2, (VEST,)),))]) == [] == S._worn([replace(d, carry=None)])      # 没看到主 C 带了什么


def test_a_change_made_to_unlock_someone(zh, table, planner):
    """扎克要先上 5 个海之歌或者主宰：3-2 换上的安妮、塔里克凑了条件，3-3 商店里才有扎克。金币多的那次卖了人。"""
    log = Log(zh, table)(0, stage="3-1", bar=True, level=6, gold=30).board(5, "Olaf Nasus Sett Kennen Jhin").team(38, "Jhin Olaf Nasus Sett Kennen")
    log(40, stage="3-2").board(45, "Annie Taric Yorick Jhin Nasus").team(78, "Jhin Annie Nasus Taric Yorick")
    log(80, stage="3-3").shop(81, "Zac Ashe Olaf Sett Nasus", 40).shop(90, "- Ashe Olaf Sett Nasus", 36).board(95, "Zac Annie Taric Yorick Nasus")
    log.team(118, "Annie Zac Nasus Taric Yorick")(120, stage="3-4")
    game = build(log.rows, zh, table, 160.0)[0]
    d = D.digest(game, zh, planner)
    (turn,) = d.turns
    zac, annie, taric = units("Zac Annie Taric")
    assert turn.stage == "3-2" and {who: set(by) >= {annie, taric} for who, by in turn.toward} == {zac: True}
    assert D.why_text(turn, zh).endswith("凑了 扎克 的解锁条件") and turn.reasons == ("刚解锁、凑解锁条件",)
    cards = {c.unit: c for c in D.key_cards(game, [zh.comp(THRESH), zh.comp(ASHE)], planner)}
    assert zac not in cards and D.card_text(D.Card(zac, 1, "3-3", 1, "3-3"), zh) == "扎克 见过 1 张（3-3），买了 1 张（3-3）"
    jhin, thresh = (cards[u] for u in units("Jhin Thresh"))
    assert D.card_text(jhin, zh) == "烬 没见过" and D.card_text(thresh, zh) == "锤石 没见过（要解锁）"


def test_doubts_name_the_rounds_that_do_not_add_up(zh, table):
    log = Log(zh, table)(0, stage="2-5", bar=True, level=4, health=[90, 2]).board(5, "Olaf Taric Nasus")
    log(40, stage="2-7", health=[95, 2], level=6)(80, stage="3-1")(81, traits={"rows": [], "hidden": 0, "missing": 9})
    log(82, units=[6, 6])
    game = build(log.rows, zh, table, 120.0)[0]
    said = D.doubts(game, zh)
    assert D.digest(game, zh).unsure[-1] == "3-1" and D.digest(game, zh).shaky          # 场上 6 个，只推出 3 个
    assert any(x.startswith("2-7 前面缺 1 回合") and "血量从 90 变成 95" in x and "升了 2 级" in x for x in said)
    assert len(said) == 2 and said[-1] == "没看到最后第几名"
    skip = Augment("DA_TimeSkip", "时间跳跃", "gold", "在接下来的3个回合中禁用你的商店。然后获得32经验值。")
    game.augments = ("DA_TimeSkip",)                                         # 一次给很多经验：升两级不奇怪
    assert "升了" not in "".join(D.doubts(game, replace(zh, augments={**zh.augments, skip.id: skip})))


@pytest.mark.parametrize("desc, odd", [
    ("你无法选择你的选秀奖励。每次选秀回合获得额外的6玩家生命值和8金币。", False),
    ("立刻获得4金币、4玩家生命值和4次刷新。", True),                          # 只给 4，多出来 6 还是对不上
    ("你失去20玩家生命值，但在5个玩家对战回合后，获得3个4费弈子和5金币。", True),
    ("每损失1玩家生命值，你的队伍获得40生命值和0.4%攻击速度。", True),
])
def test_health_an_augment_gives_is_not_a_doubt(zh, table, desc, odd):
    """有的海克斯会给血：多出来的不比它给的多，就不是认错了。"""
    log = Log(zh, table)(0, stage="2-3", bar=True, level=4, health=[92, 2])(40, stage="2-4")(80, stage="2-5", health=[98, 2])
    game = build(log.rows, zh, table, 120.0)[0]
    assert any("血量从 92 变成 98" in x for x in D.doubts(game, zh))
    gift = Augment("DA_Gift", "给血的", "gold", desc)
    game.augments = (gift.id,)
    assert any("血量" in x for x in D.doubts(game, replace(zh, augments={**zh.augments, gift.id: gift}))) == odd


# ---- 一回合的流水账 --------------------------------------------------------------


def test_one_round_step_by_step(zh, table):
    """升级、每批商店买了谁、装备、海克斯按先后写；没见格子变空、按金币推出来的写明白。"""
    log = Log(zh, table)(0, stage="4-1", bar=True, level=7, health=[60, 4]).shop(1, "Ashe Olaf Sett Kennen Taric", 50)
    log.board(5, "Olaf Taric Nasus Sett Kennen")(40, stage="4-2", bar=False)(40, choice={"kind": "augment", "cards": ["DA_BeltSmith1", "DA_ClearMind", "DA_TheTraitTree"]})
    log(46, choice=None, bar=True).shop(46.5, "Mel Jhin Olaf Sett Nasus", 54).shop(50, "- Jhin Olaf Sett Nasus", 50)
    log(52, level=8, gold=46)(53, items=bench("BFSword"))(54, augments=[["DA_ClearMind"]])
    log.shop(60, "Thresh Ashe Taric Annie Lulu", 44).shop(64, "Galio KSante Vi Ashe Olaf", 38).board(66, "Mel Thresh Jhin Galio Nasus")
    log(70, gold=58)(71, gold=75)(74, gold=92)                         # 捡到的钱：挨着的几次合成一行
    log.team(76, "Mel2 Jhin Nasus Galio")(80, stage="4-3")
    (game,) = build(log.rows, zh, table, 100.0)
    said = story(game, "4-2", log.rows, zh).splitlines()
    assert said[0] == "4-2（0:40 起 40 秒）7 级 54 金 60 血"              # 升级之前
    assert said[1:7] == [
        "  +0 秒 海克斯 腰带铁匠 / 清晰头脑 / 羁绊之树，选了 清晰头脑（想了 6 秒）".replace("腰带铁匠", zh.name("DA_BeltSmith1")).replace(
            "清晰头脑", zh.name("DA_ClearMind")).replace("羁绊之树", zh.name("DA_TheTraitTree")),
        "  +6 秒 自动刷新 梅尔、烬、奥拉夫、瑟提、内瑟斯｜买 梅尔｜剩 46 金",
        "  +12 秒 升 8",
        "  +13 秒 装备栏多了 暴风大剑",
        "  +20 秒 搜牌 锤石、艾希、塔里克、安妮、璐璐｜买 锤石（按金币推的）｜剩 40 金",
        "  +24 秒 搜牌 加里奥、奎桑提、蔚、艾希、奥拉夫｜剩 92 金",
    ]
    assert said[7] == "  +30 秒 多了 54 金"
    assert said[8].startswith("  棋盘 ") and "梅尔 2 星" in said[8] and said[-1] == "  伤害从高到低 梅尔、烬、内瑟斯、加里奥"
    assert story(game, "5-5", log.rows, zh) == "5-5：没有这一回合"


def test_equally_priced_sales_name_everyone_they_could_be(zh, table):
    """艾希和内瑟斯都是二费，同一回合先后卖掉：看得出卖了这两个，看不出谁先谁后。"""
    log = Log(zh, table)(0, stage="2-5", bar=True, level=5).shop(1, "Ashe Nasus Olaf Lux Annie", 20).shop(2, "- - Olaf Lux Annie", 16)
    log.board(5, "Ashe Nasus Taric Mel Jhin").team(38, "Jhin Ashe Nasus Taric Mel")(40, stage="2-6")(50, gold=18)(60, gold=20)
    log.board(65, "Taric Mel Jhin").team(78, "Jhin Taric Mel")
    (game,) = build(log.rows, zh, table, 80.0)
    said = [line for line in story(game, "2-6", log.rows, zh).splitlines() if "卖牌" in line]
    assert said == [f"  +{t} 秒 卖牌 +2 金，多半是 艾希 或 内瑟斯" for t in (10, 20)] or said == [
        f"  +{t} 秒 卖牌 +2 金，多半是 内瑟斯 或 艾希" for t in (10, 20)]


def test_gold_left_before_a_roll():
    """搜牌之前剩多少：金币和商店变的先后差一点也行；搜的同时捡到 1 块、免费搜牌都不加错。"""
    gold = [Span(0, 9.8, 24), Span(9.8, 20, 22), Span(20, 29.9, 18), Span(29.9, 40, 17), Span(40, 60, 12), Span(60, 60.2, 8), Span(60.2, 90, 6)]
    assert [_before_roll(gold, t) for t in (10, 30, 50, 60.3)] == [24, 18, 12, 8]


# ---- 很多局 --------------------------------------------------------------------


def test_summary_lists_only_what_differs(zh, table, planner):
    games = [build(*(rows, zh, table, end))[0] for rows, end in (
        played(zh, table), played(zh, table, place=6), played(zh, table, final="Ashe Annie Lulu Taric Zac", place=1))]
    digests = [D.digest(g, zh, planner, f"对局 {i}") for i, g in enumerate(games, 1)]
    said = S.summary(digests, zh, planner)
    assert said.startswith("3 局，平均第 3.00。定阵点 ") and "最后的阵容：" in said
    assert "古典乐 锤石：2 局，平均第 4.00，4-2 起 2 局，中位 4-2 升 8，一局搜 0 次" in said and "主宰 艾希：1 局，平均第 1.00" in said
    differing = [d for d in digests if any(p.verdict == "other" for p in d.points)]
    assert said.count("选路要") == len(differing) >= 1 and "选得不一样的局" in said
    assert "追二费的到定阵回合时，主 C 手里中位 0 张（1 局" in said
    # 12 个定阵点里，对局 3 的 4-2、5-1 装备只接得上没解锁的锤石，比不了
    listed, ladder = (int(n) for n in re.search(r"选路前 3 条里：(\d+)/10；.*榜单前 3 名：(\d+)/10", said).groups())
    assert listed == sum(p.listed for d in digests for p in d.points) and ladder == 10      # 小份数据里最强的三条就有这两套
    assert S.summary([], zh) == "还没有认过的局。"
    assert "还有 1 局没列" in S.summary(digests, zh, planner, most=len(differing) - 1)


# ---- 核对拼图 ------------------------------------------------------------------


def test_sheets_show_hud_pieces_without_other_players(en, zh, table, tmp_path):
    g = Script(en, table, stage="2-1", level=5, xp=(2, 20), gold=10, health=(90, 2), shop=units("Sett Nasus Varus Kennen Elise"))
    for k in range(1, 8):
        g.board("Olaf Taric Nasus Sett Kennen", 4, stage=f"2-{k}", team=()).board("Olaf Taric Nasus Sett Kennen", 2, fight=True)
        g.wait(1, team=units("Olaf Taric Nasus"))
    paint = Painter(en)
    video = FakeVideo(g.steps, paint)
    video.at = lambda times: (video.frame(t) for t in times)
    log = Log(zh, table)(0, bar=True, level=5, gold=10, health=[90, 2], units=[5, 5])
    for k in range(1, 8):
        log(7.0 * (k - 1), stage=f"2-{k}").board(7.0 * (k - 1) + .5, "Olaf Taric Nasus Sett Kennen")
        log.team(7.0 * k - .5, "Olaf Taric Nasus")
    (game,) = build(log.rows, zh, table, 49.0)
    out = sheets(video, Hud(), game, log.rows, 49.0, en, tmp_path, "对局")
    assert [p.name for p in out] == ["对局_核对拼图1.png", "对局_核对拼图2.png"]
    with Image.open(out[0]) as image:
        assert image.size == (TILE_W, PER_IMAGE * (TILE_H + 6) - 6) and max(image.size) <= 1568
        assert np.asarray(image)[:TILE_H].std() > 20
        x, y = TEAM_AT                                        # 打完时的头像从左到右排开，第一个就是奥拉夫
        face = np.asarray(image)[y + 6:y + 28, x + 6:x + 34].astype(float)          # 再往下压着星星
    drawn = np.asarray(Image.fromarray(pattern(units("Olaf")[0])[..., :3]).resize((28, 28), Image.LANCZOS))[:22].astype(float)
    assert np.corrcoef(face.ravel(), drawn.ravel())[0, 1] > 0.9
    # 只裁自己的东西：玩家列表里除了自己那一格血量，别的都不在拼图上；头像也只在看得到伤害统计的那一刻才裁
    from tft_helper.vod.sheet import PIECES

    assert all(box.x1 < H.HEALTH.x0 for box, _, _ in PIECES if box.anchor != "left")


def test_sheet_rounds_start_with_the_doubtful_ones(game):
    stages = [r.stage for r in choose(game, ["3-3", "4-7"], 4)]
    assert len(stages) == 4 and {"3-3", "4-7"} <= set(stages) and stages == sorted(stages)
    assert len(choose(game, [], 99)) == len(game.rounds)
    readings = [Reading(0, "bar", True), Reading(10, "units", [5, 6]), Reading(20, "units", [6, 6]), Reading(30, "bar", False)]
    assert moment(game.rounds[0], readings, 40) == 21
    assert moment(game.rounds[3], readings, 500) is None                 # 这回合一直看不到自己的商店
    assert team_moments(game, readings) == {} and team_moments(game, Log().team(37, "Olaf ?").team(38, "Olaf Nasus").rows) == {"3-1": 38}


# ---- 整个文件夹 ----------------------------------------------------------------


@pytest.fixture()
def folder(tmp_path, monkeypatch, zh, en, table, planner):
    """三个录像文件（里面是空的）。识别换成假的：读数现成，第二个打不开。"""
    monkeypatch.setenv("TFT_KIT_CACHE", str(tmp_path / "cache"))
    monkeypatch.setattr(cli.Session, "snap", lambda self, lang: {"zh": zh, "en": en}[lang])
    monkeypatch.setattr(cli.Session, "planner", lambda self: planner)
    monkeypatch.setattr(IconFiles, "png", lambda self, kind, ident: None)
    asked: list[str] = []

    def recognize(session, path, args):
        asked.append(path.name)
        if "坏" in path.name:
            raise cli.VideoError("打不开这个录像")
        rows, end = played(zh, table, place=len(asked))
        return rows, {"video": path.name, "end": end, "asked": [args.start, args.end], "bar": 0.0, "lang": "en", "version": VERSION}

    monkeypatch.setattr(cli, "recognize", recognize)
    place = tmp_path / "录像"
    place.mkdir()
    for name in ("a.mp4", "b 坏的.mkv", "c.MP4", "说明.txt"):
        (place / name).write_bytes(b"")
    return place, asked


def test_a_folder_is_done_once_and_summed_up(folder, capsys):
    place, asked = folder
    assert cli.main([str(place)]) == 0
    said = capsys.readouterr().out
    assert asked == ["a.mp4", "b 坏的.mkv", "c.MP4"]
    assert "[1/3] a：第 1" in said and "[2/3] b 坏的.mkv：没认成" in said and "[3/3] c：第 3" in said
    assert "2 局，平均第 2.00" in said and "没认成的 1 个" in said
    assert {p.name for p in place.iterdir()} >= {"a.html", "a.json", "a.readings.jsonl", "汇总.txt", "汇总.json"}
    saved = (place / "汇总.txt").read_text(encoding="utf-8")
    assert "3-2 6 级" in saved and "\na｜1｜古典乐 锤石｜4-2｜" in saved
    assert len(json.loads((place / "汇总.json").read_text(encoding="utf-8"))) == 2

    # 再跑一次：认过的不再认；录像删了、读数还在的也算
    (place / "c.MP4").unlink()
    (place / "b 坏的.mkv").unlink()
    asked.clear()
    assert cli.main([str(place)]) == 0
    assert asked == [] and "2 局" in capsys.readouterr().out
    assert cli.main([str(place / "a.mp4"), "--again"]) == 0 and asked == ["a.mp4"]


def test_the_record_next_to_a_video_is_used(folder, capsys):
    place, _ = folder
    (place / "a.metatft.json").write_text(json.dumps({"place": 4, "last_round": "5-1", "units": None}), encoding="utf-8")
    (place / "c.metatft.json").write_text("写坏了", encoding="utf-8")
    assert cli.main([str(place)]) == 0
    assert "和 MetaTFT 的记录比了 1 局：名次 0/1，最后一回合 1/1\n" in capsys.readouterr().out
    saved = (place / "汇总.txt").read_text(encoding="utf-8")
    assert "  和 MetaTFT 的记录比 名次 0/1 最后一回合 1/1｜名次 认成 1，其实是 4\n" in saved
    assert "\na｜4｜" in saved                # 后面的汇总都用记录里的名次


def test_summary_only_uses_what_is_already_there(folder, capsys):
    place, asked = folder
    assert cli.main([str(place / "a.mp4")]) == 0
    page = (place / "a.html").read_text(encoding="utf-8")
    assert "定阵点" in page and "选路首选" in page
    (place / "a.html").unlink()
    asked.clear()
    assert cli.main([str(place), "--summary"]) == 0
    assert asked == [] and "还有 2 个录像没认过" in capsys.readouterr().out and not (place / "a.html").exists()


def test_folders_of_several_players_go_into_one_summary(folder, tmp_path, capsys):
    """每位选手一个文件夹，读数已经有了：一起汇总，每局前面写上是谁的，照着那个名字也找得到。"""
    place, _ = folder
    folders = [tmp_path / name for name in ("选手甲-1220", "选手乙")]
    assert cli.main([str(place / "a.mp4")]) == 0
    for k in folders:
        k.mkdir()
        (k / "2026-12-20 P01.readings.jsonl").write_bytes((place / "a.readings.jsonl").read_bytes())
    capsys.readouterr()
    assert cli.main([*map(str, folders), "--summary", "--out", str(tmp_path / "一起")]) == 0
    said = capsys.readouterr().out
    assert "[1/2] 选手甲 2026-12-20 P01：第 1" in said and "[2/2] 选手乙 2026-12-20 P01：第 1" in said
    assert "2 位选手" in said and "\n  选手甲：1 局，" in said and "\n  选手乙：1 局，" in said
    rows = json.loads((tmp_path / "一起" / "汇总.json").read_text(encoding="utf-8"))
    assert [row["player"] for row in rows] == ["选手甲", "选手乙"]
    assert cli.main([*map(str, folders), "--game", "选手乙 2026-12-20 P01"]) == 0
    said = capsys.readouterr().out
    assert "选手乙 2026-12-20 P01：第 1" in said and "选手甲" not in said


def test_old_readings_are_used_with_a_hint(folder, capsys):
    place, asked = folder
    assert cli.main([str(place / "a.mp4")]) == 0
    saved = place / "a.readings.jsonl"
    first, rest = saved.read_text(encoding="utf-8").split("\n", 1)
    meta = json.loads(first)
    del meta["meta"]["version"]
    saved.write_text(json.dumps(meta, ensure_ascii=False) + "\n" + rest, encoding="utf-8")
    asked.clear()
    capsys.readouterr()
    assert cli.main([str(place / "a.mp4")]) == 0
    assert asked == [] and "要重认加 --again" in capsys.readouterr().err
    assert cli.main([str(place / "a.mp4"), "--end", "2:00"]) == 0 and asked == ["a.mp4"]      # 要看的不是同一段


def test_a_summary_never_opens_the_videos(folder, monkeypatch, capsys):
    """只要汇总的：认法后来改过一点也不去补看录像，写一句怎么补；不加 --summary 才补。"""
    place, asked = folder
    assert cli.main([str(place)]) == 0
    for name in "ac":
        saved = place / f"{name}.readings.jsonl"
        saved.write_text(saved.read_text(encoding="utf-8").replace(f'"version": {VERSION}', f'"version": {VERSION - 1}'), encoding="utf-8")
    looked: list[str] = []
    monkeypatch.setattr(cli, "relook", lambda session, path, readings, meta, kinds: looked.append(path.name) or readings)
    asked.clear()
    capsys.readouterr()
    assert cli.main([str(place), "--summary"]) == 0
    assert "有 2 个用的是以前认的读数，认法后来改过，不加 --summary 再跑一次就补看" in capsys.readouterr().err and looked == asked == []
    assert cli.main([str(place / "a.mp4")]) == 0 and looked == ["a.mp4"] and "补看" not in capsys.readouterr().err.split("看完了")[1]


def test_only_the_asked_rounds_are_printed(folder, capsys):
    place, _ = folder
    assert cli.main([str(place / "a.mp4"), "--round", "4-2", "9-9"]) == 0
    said = capsys.readouterr().out
    assert "4-2（" in said and "9-9：没有这一回合" in said and "3-3" not in said and not (place / "a.html").exists()


def test_an_empty_folder_and_a_missing_file_say_so(folder, tmp_path, capsys):
    (tmp_path / "空的").mkdir()
    assert cli.main([str(tmp_path / "空的")]) == 2 and "没有录像" in capsys.readouterr().err
    assert cli.main([str(tmp_path / "没有.mp4"), str(tmp_path)]) == 2 and "找不到文件" in capsys.readouterr().err


def test_sheets_need_the_video_itself(folder, capsys):
    place, _ = folder
    assert cli.main([str(place / "a.mp4")]) == 0
    assert cli.main([str(place / "a.readings.jsonl"), "--sheet"]) == 2
    assert "给录像文件" in capsys.readouterr().err
