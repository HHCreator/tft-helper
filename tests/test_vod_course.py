"""一局里的起伏：输赢、连胜连败、过渡、先拿着的牌、不顺以后、贪还是稳、大搜凑没凑齐。读数是编的，不联网。"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import replace
from types import SimpleNamespace

import pytest

from test_vod_game import Log
from tft_fake import ASHE, DRAVEN, QIYANA, THRESH, details, planner, snap  # noqa: F401 — fixture
from vod_fake import table, unit, units, zh  # noqa: F401 — fixture
from tft_helper.dev.follow import follow
from tft_helper.dev.routes import KINDS, ODDS, OPENED, OTHERS_GONE, POOL, Hand, hit_chance, slot_chance
from tft_helper.vod import cli
from tft_helper.vod import course as K
from tft_helper.vod import digest as D
from tft_helper.vod import summary as S
from tft_helper.vod.board import BoardGuess
from tft_helper.vod.game import Game, Offer, Round, ShopEvent, build
from tft_helper.vod.stock import Stock

EDGE = "DA_InfinityEdge"
EARLY = "Qiyana Evelynn Kennen Gragas Ekko KSante"          # tft_fake 里奇亚娜那条路平时的过渡


def beats(**health: int | None) -> tuple[K.Beat, ...]:
    """s2_1=100 → 2-1 开始时 100 血。"""
    return K.beats_of(Game([Round(name[1:].replace("_", "-"), 0, 0, health=hp) for name, hp in health.items()]))


@pytest.fixture()
def game(zh, table):
    """奇亚娜那条路：2-1 起一个个上人，2-5 到 3-1 连输三回合，3-2 赢了；3-3 花 24 块搜 12 次，到手两张奇亚娜；4-1 换成锤石那套，4-2 起连输。"""
    log = Log(zh, table)(0, bar=True, stage="2-1", level=4, health=[100, 1])
    log.shop(1, "Qiyana Evelynn Kennen Gragas Sett", 20).shop(2, "- Evelynn Kennen Gragas Sett", 18)
    hp = {"2-2": 100, "2-3": 100, "2-4": 100, "2-5": 100, "2-6": 94, "2-7": 88, "3-1": 88, "3-2": 80, "3-3": 80, "3-5": 80, "3-6": 80, "3-7": 80,
          "4-1": 80, "4-2": 80, "4-3": 66, "4-5": 50, "4-6": 30}
    for i, (stage, health) in enumerate(hp.items(), 1):
        t = 40.0 * i
        log(t, stage=stage, health=[health, 7 if stage >= "4-2" else 2], level=4 if stage < "2-5" else 5 if stage < "3-2" else 6 if stage < "4-1" else 8)
        if stage == "3-3":
            log.shop(t + 1, "Ashe Olaf Taric Kennen Sett", 30)
            for k in range(12):
                shop = ("Qiyana Lux Annie Olaf Kayn", "Lulu Ashe Varus Elise Ziggs")[k % 2] if k < 4 else ("Taric Lux Annie Olaf Kayn", "Lulu Ashe Varus Elise Ziggs")[k % 2]
                log.shop(t + 5 + 2 * k, shop, 28 - 2 * k - 2 * (k + 1) // 2 * (k < 4) - 4 * (k >= 4))
                if k in (0, 2):
                    log.shop(t + 5.5 + 2 * k, "- " + shop.split(" ", 1)[1], 28 - 2 * k - 2 * (k // 2 + 1))
        if stage != "2-4":
            log.board(t + 12, "Galio KSante Nasus Thresh Jhin Mel" if stage >= "4-1" else " ".join(EARLY.split()[:4 if stage < "2-5" else 5 if stage < "3-2" else 6]))
    end = 40.0 * (len(hp) + 1)
    log(end - 3, bar=False)(end - 1, result={"place": 6})
    return build(log.rows, zh, table, end)[0]


# ---- 输赢 ----------------------------------------------------------------------


def test_winning_and_losing_is_read_from_the_health():
    """掉了血就是输。选秀、野怪不算，连胜连败也不断；看不清血量的回合从头数起。"""
    got = beats(s1_4=100, s2_1=100, s2_2=100, s2_3=98, s2_4=95, s2_5=95, s2_6=90, s2_7=84, s3_1=84, s3_2=84, s3_3=None, s3_5=70, s3_6=60, s3_7=50)
    assert [b.won for b in got] == [None, True, False, False, None, False, False, None, True, None, None, False, False, None]
    assert [b.lost for b in got] == [0, 0, 2, 3, 0, 5, 6, 0, 0, 0, 0, 10, 10, 0]
    assert [b.streak for b in got] == [0, 0, 1, -1, -2, -2, -3, -4, -4, 1, 0, 0, -1, -2]


def test_what_a_broken_streak_costs(zh):
    """连着输三回合以后赢了一回合：和继续输的比，三回合以后金币和血差多少。"""
    d = D.Digest("甲", 4, "", 0, 0, "", "3-5", (), (), (), (), (), 9)
    lose = K.Beat("2-6", 5, 30, 80, 7, streak=-3, won=False, lost=6)
    after = [K.Beat(stage, 5, gold, hp, 7) for stage, gold, hp in (("2-7", 35, 74), ("3-1", 40, 74), ("3-2", 50, 60))]
    broke = replace(d, course=K.Course(beats=(replace(lose, won=True, lost=0), *(replace(b, gold=b.gold - 10, health=b.health + 10) for b in after))))
    (line,) = K._streaks([replace(d, course=K.Course(beats=(lose, *after)))] * 8 + [broke] * 8)
    assert line == "  连败 3 回合以上：断了的 8 次，3 回合以后金币 +10、血 -10；没断的 8 次，3 回合以后金币 +20、血 -20。断在 2 阶段 8 次"
    (line,) = K._fought([broke] * 8 + [replace(d, course=K.Course(beats=(lose,)))] * 8)
    assert line == "  每回合输赢（看得清血量的 16 回合）：2 阶段赢 50%、输一回合掉 6 血"


# ---- 大搜 ----------------------------------------------------------------------


def test_the_chance_of_one_slot():
    left = POOL[4] - 3
    assert slot_chance(8, 4, left, 15) == pytest.approx(ODDS[8][4] * left / (15 * POOL[4] * (1 - OTHERS_GONE) + left)) and slot_chance(8, 4, -1) == 0.0
    assert slot_chance(8, 4, left) == slot_chance(8, 4, left, KINDS[4] - 1 + OPENED)
    assert hit_chance(8, 4, 1, 1, 0, 3.0) == pytest.approx(1 - (1 - slot_chance(8, 4, left)) ** 5)


def test_a_roll_down_is_judged_by_what_he_held_before(planner):
    """追的是搜之前最接近凑齐的主 C，不是他后来走的；该见到几张按每一批那时牌池里还剩几张算。"""
    ashe, qiyana, draven = (planner.carry(planner.snap.comp(c)) for c in (ASHE, QIYANA, DRAVEN))
    routes = [SimpleNamespace(comp=planner.snap.comp(c)) for c in (DRAVEN, QIYANA, ASHE)]
    twos = {u.id for u in planner.snap.units.values() if u.cost == ashe.cost and u.unlockable} - {ashe.unit}
    hand = Hand(copies={ashe.unit: 7, qiyana.unit: 5, draven.unit: 2}, now=(3, 2), sealed=frozenset(twos))
    alone, full = planner.others(ashe.unit, 0), planner.others(ashe.unit, len(twos))              # 二费里另外一种都没解锁、全解锁了
    offers = [Offer(0, "still", (ashe.unit,) * 5, 6), Offer(1, "refresh", (ashe.unit, "x", "", None, "y"), 6), *(Offer(t, "roll", (ashe.unit, *"xyzw"), 6) for t in range(2, 9))]
    r = Round("3-2", 0, 30, level=6, level_start=6, gold_start=50, gold_end=20, rolls=7, offers=offers, bought=[ShopEvent(1.5, "buy", ashe.unit), ShopEvent(9, "buy", "x")])
    down = K._down(r, hand, Stock(copies={ashe.unit: 8}), routes, planner)
    assert (down.unit, down.have, down.after, down.need, down.done) == (ashe.unit, 7, 8, 9, False)
    assert (down.paid, down.shops, down.seen, down.gold, down.left) == (7, 8, 8, 50, 20)             # 没换过的那批上回合数过了
    left = POOL[ashe.cost] - planner.usual[ashe.unit] - 7
    gone = round(planner.usual[ashe.unit], 2)
    assert down.due == pytest.approx(3 * slot_chance(6, ashe.cost, left, alone) + 7 * 5 * slot_chance(6, ashe.cost, left - 1, alone), abs=0.01)
    assert down.chance == pytest.approx(hit_chance(6, ashe.cost, 9, 8, 7, gone, alone), abs=0.001) and down.most > down.chance
    # 别的二费解锁得越多，要追的越少见
    crowded = K._down(r, replace(hand, sealed=frozenset()), Stock(copies={ashe.unit: 8}), routes, planner)
    assert len(twos) and crowded.due < down.due and crowded.chance == pytest.approx(hit_chance(6, ashe.cost, 9, 8, 7, gone, full), abs=0.001)
    # 搜了两次才升 7 级：每一批照那一刻的等级算该见到几张，机会照搜得最多的那一级算；这回合占得最久的是几级不管用
    late = replace(r, level=6, offers=[replace(o, level=7) if o.t >= 4 else o for o in offers])
    down = K._down(late, hand, Stock(copies={ashe.unit: 8}), routes, planner)
    assert (down.level, down.shops, down.seen) == (7, 8, 8) and down.chance == pytest.approx(hit_chance(7, ashe.cost, 9, 8, 7, gone, alone), abs=0.001)
    early, then = (slot_chance(level, ashe.cost, left - 1, alone) for level in (6, 7))
    assert down.due == pytest.approx(3 * slot_chance(6, ashe.cost, left, alone) + 2 * 5 * early + 5 * 5 * then, abs=0.01)
    assert K._down(replace(r, offers=[replace(o, level=None) for o in offers]), hand, Stock(), routes, planner) is None                       # 没看到几级
    assert K._down(replace(r, rolls=4), hand, Stock(), routes, planner) is None
    assert K._down(r, replace(hand, copies={ashe.unit: 9, qiyana.unit: 9, draven.unit: 9}), Stock(), routes, planner) is None                 # 都凑齐了，不是在追谁
    assert K._down(r, replace(hand, sealed=frozenset({ashe.unit})), Stock(), routes, planner).unit == qiyana.unit                              # 没解锁的搜不到


def test_the_first_card_of_an_unlocked_champion_is_not_drawn(zh):
    """刚解锁的英雄，第一张固定会来，不算进各费的比例；以后再来的才是抽的。没换过的、没看到几级的也不算。"""
    ashe, lux = units("Ashe Lux")
    offers = [Offer(0, "still", (lux,) * 5, 5), Offer(1, "refresh", (lux, None, "", lux, ashe), 5), Offer(2, "roll", (ashe, lux, "", "", ""), 6), Offer(3, "roll", (ashe,) * 5)]
    assert zh.units[ashe].unlockable and not zh.units[lux].unlockable
    assert list(K._drawn(Game([Round("2-1", 0, 30, offers=offers)]), zh)) == [(5, lux), (5, lux), (6, ashe), (6, lux)]


def test_the_calibration_of_the_roll_downs():
    d = D.Digest("甲", 4, "", 0, 0, "", "3-5", (), (), (), (), (), 9)
    down = K.Down("3-2", 6, 50, 20, 8, 9, "x", 5, 9, 9, 0.3, 0.6, 5, 4.0)
    found = replace(d, course=K.Course(downs=(down, replace(down, after=8), replace(down, chance=0.8, most=0.9, seen=1, due=2.0)),
                                       shops=((5, 1, 900), (6, 1, 30), (6, 2, 50), (6, 3, 20))))
    (line,) = K._dug([found])
    assert line == ("  大搜 3 次，追的是搜之前最接近凑齐的主 C。算出来的机会四成以下的 2 次凑齐 50%（算的是 30%，剩下的钱也搜掉 60%）；"
                    "七成以上的 1 次凑齐 100%（算的是 80%，剩下的钱也搜掉 90%）。照概率一共该见到 10 张，见到了 11 张")
    assert K._stocked([found]) == ["  商店里各费的比例（见到的/选路用的）：6 级（100 张）1 费 30%/30%、2 费 50%/40%、3 费 20%/25%、4 费 0%/5%、5 费 0%/0%"]


# ---- 一局 ----------------------------------------------------------------------


def test_one_game(game, zh, planner):
    c = D.digest(game, zh, planner, "对局 1").course
    at = {b.stage: b for b in c.beats}
    assert (at["2-3"].won, at["2-5"].won, at["2-5"].lost, at["2-6"].streak, at["3-2"].streak) == (True, False, 6, -1, -3) and at["3-2"].won
    assert dict(c.bridges)[5] == tuple(sorted(units("Qiyana Evelynn Kennen Gragas Ekko"), key=dict(c.bridges)[5].index)) and set(dict(c.bridges)) == {4, 5, 6, 8}
    (down,) = c.downs
    assert (down.stage, down.level, down.paid, down.unit, down.have, down.after) == ("3-3", 6, 12, unit("Qiyana"), 1, 3) and not down.done
    order = [r.stage for r in game.rounds]
    happened = {(name, order[k]) for name, k in c.mishaps}
    assert (K.DRIED, "3-5") in happened and (K.SNAPPED, "3-3") in happened and (K.LOW, "4-2") in happened and (K.LOW, "3-2") not in happened
    assert {n for (level, cost, n) in c.shops} and all(level in (4, 6, 8) for level, _, _ in c.shops)
    assert [s["stage"] for s in c.spots] == ["2-2", "2-5", "3-2", "3-5", "4-2"] and all("won" not in s for s in c.spots)
    assert D.digest(game, zh, planner, old="2026-12-10").course.spots == () == D.digest(game, zh).course.downs                      # 旧版本的不和选路比


def test_a_spot_only_knows_what_he_knew(game, zh, planner):
    spots = {s["stage"]: s for s in D.digest(game, zh, planner).course.spots}
    now = spots["3-2"]
    assert (now["level"], now["health"], now["rank"], now["streak"], now["like"]) == (6, 80, 2, -3, QIYANA) and now["copies"][unit("Qiyana")] == 1
    assert set(now["on"]) == set(units("Qiyana Evelynn Kennen Gragas Ekko"))                              # 场上还是上回合那些人
    assert spots["4-2"]["like"] == THRESH and spots["2-5"]["on"] == sorted(units("Qiyana Evelynn Kennen Gragas")) and spots["2-2"]["on"] == []
    first = next(x for x in now["routes"] if x["comp"] == QIYANA)
    have, need, chance = first["keys"][unit("Qiyana")]
    assert first["joined"] and need == 9 and 0 <= chance <= 1 and first["place"] == round(first["place"], 2)
    json.dumps(list(spots.values()), ensure_ascii=False)


def test_cards_that_fit_several_routes(game, zh, planner):
    c = D.digest(game, zh, planner).course
    listed = [x.comp for x in follow(planner, Hand(copies={unit("Qiyana"): 1}, on=frozenset(units("Qiyana Evelynn Kennen Gragas")), now=(2, 5))).routes]
    first = {x.uses for x in c.kept if x.stage == "2-5"}
    assert first <= set(range(len(listed) + 1)) and {x.stage for x in c.kept} == set(K.FLEXED)
    d = D.digest(game, zh, planner)
    kept = (K.Kept("2-5", 3, 9, True), K.Kept("2-5", 0, 1, False), K.Kept("3-2", 1, 2, True), K.Kept("3-2", 1, 4, False))
    hand, later = K._flexible([replace(d, course=replace(c, kept=kept))] * 2)
    assert "2-5 三条都用得上 1.0 个、两条 0.0 个、一条 0.0 个、都用不上 1.0 个，一半以上是它的人的有" in hand and "3-2 三条都用得上 0.0 个" in hand
    assert later == "    后来最后在场上的：三条都用得上的 100%（又留了 9 回合），一条的 50%（又留了 3 回合），都用不上的 0%（又留了 1 回合）"
    assert K._flexible([replace(d, course=K.Course())]) == []


# ---- 很多局 --------------------------------------------------------------------


def test_bridges_are_compared_with_the_usual_ones(game, zh, planner):
    d = D.digest(game, zh, planner)
    usual = planner.stats[d.comp].early
    his = {level: tuple(sorted(rates, key=lambda u: (-rates[u], u))[:level]) for level, rates in usual.items()}
    same = replace(d, course=replace(d.course, bridges=tuple(his.items())))
    first, second = K._bridged([same] * 8, zh, planner)
    assert "5 级 5.0 个（和别的路 " in first and "7 级 7.0 个" in first and second.startswith(f"    {zh.comp(d.comp).name}：5 级 ") and " 8/8" in second
    assert K._bridged([same], zh, None) == [] and K._bridged([replace(same, comp="")] * 8, zh, planner) == []


def test_do_they_change_after_a_mishap(game, zh, planner):
    """和同一回合没出事的局比；旧版本的录像看不出合不合得出装备，不拿来当没出事的。"""
    d = D.digest(game, zh, planner)
    k = next(k for k, b in enumerate(d.course.beats) if b.stage == "3-2")
    turn = replace(d.moves[0], stage="3-3", big=True, gear=None)
    hit = replace(d, place=6, moves=(turn,), course=replace(d.course, mishaps=((K.BARE, k), (K.SNAPPED, k))))
    calm = replace(d, place=2, moves=(), course=replace(d.course, mishaps=()))
    out = K._reacted([hit] * 8 + [calm] * 8 + [replace(calm, old="2026-12-10", place=8)] * 8)
    assert out[0] == "  不顺以后变不变："
    assert out[1] == f"    {K.BARE}（8 次）：接下来 3 回合里大变阵或者换路的 100%，同一回合没出这事的 0%；出过这事的局最后平均第 6.00，别的第 2.00"
    assert out[2].startswith(f"    {K.SNAPPED}（8 次）") and out[2].endswith("别的第 5.00") and len(out) == 3
    assert K._reacted([hit] * 7 + [calm] * 8) == []
    switch = replace(turn, before=ASHE, after=THRESH, gear=(1.0, 0.0))
    a, b = zh.comp(ASHE), zh.comp(THRESH)
    (line,) = K._turned([replace(hit, moves=(switch,)), replace(calm, moves=(switch, switch))], zh, planner)
    assert line.startswith(f"  换到另一条路的：刚出过事的 1 次，MetaTFT 里新的那条前四 {100 * (b.top4 - a.top4):+.1f} 点") and "别的时候 2 次" in line
    assert "换到更晚大搜的 1 次、更早的 0 次；" in line and K._turned([hit], zh, None) == []


def test_ahead_or_behind(game, zh, planner):
    d = D.digest(game, zh, planner)
    k = next(k for k, b in enumerate(d.course.beats) if b.stage == "4-2")

    def at(hp: int, place: int) -> D.Digest:
        return replace(d, place=place, course=replace(d.course, beats=(*d.course.beats[:k], replace(d.course.beats[k], health=hp))),
                       tempo=D.Tempo((("5-1", 9),) if hp > 50 else (), (D.Rolls("4-2", 5), D.Rolls("3-2", 9)) if hp > 50 else ()))

    (line,) = K._greedy([at(80, 1)] * 8 + [at(30, 5)] * 8)
    assert line == ("  贪还是稳，看 4-2 的血：血比 30 多的 8 局：4-1 到 4-3 搜 5 次，100% 升到 9，前四 100%，吃鸡 100%；"
                    "别的 8 局：4-1 到 4-3 搜 0 次，0% 升到 9，前四 0%，吃鸡 0%")
    assert K._greedy([at(80, 1)] * 8) == []


def test_the_rows_do_not_name_the_player(game, zh, planner):
    d = replace(D.digest(game, zh, planner, "某某 P01"), player="某某")
    half = replace(d, first="4-1")
    assert half.half
    spots, downs = K.rows([half, d, replace(d, old="2026-12-10", player="别人"), replace(d, checks=(D.Check("名次", 1, 1),))], zh)
    assert [s["game"] for s in spots] == [2] * 5 + [3] * 5 + [4] * 5 and len(downs) == 3 and "某" not in json.dumps([spots, downs], ensure_ascii=False)
    assert spots[0]["player"] == spots[-1]["player"] != spots[5]["player"] and (spots[0]["patch"], spots[5]["patch"]) == ("19.2b", "早于 19.2b")
    assert (spots[0]["final"], spots[0]["final_from"], spots[-1]["final_from"], spots[0]["went"]) == (6, "画面", "记录", d.comp)
    assert (downs[0]["unit"], downs[0]["done"]) == (unit("Qiyana"), False)


def test_the_summary_tells_the_course(game, zh, planner):
    d = D.digest(game, zh, planner)
    said = S.summary([d] * 8, zh, planner)
    assert "一局里的起伏：\n  每回合输赢（看得清血量的 " in said and "  大搜 8 次" in said and "  手里的牌，新选路列的三条里几条用得上" in said
    assert K.coursed([replace(d, course=None)], zh, planner) == []
