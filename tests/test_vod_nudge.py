"""录像识别：拿到指着一个羁绊的海克斯、纹章以后，最后的阵容跟着它走了没有。"""

from __future__ import annotations

from dataclasses import replace

from test_vod_digest import JAZZ
from test_vod_game import Log
from tft_fake import THRESH
from vod_fake import en, table, units, zh  # noqa: F401 — fixture
from tft_helper.data.models import Augment
from tft_helper.vod import digest as D
from tft_helper.vod import nudge as N
from tft_helper.vod.game import build

DICE, CLASSIC, SINGER = "DA_Renegade19_HighRolling", "DA_Virtuosos19_Emblem", "DA_Frontman19_Emblem"
PUNK, CLASSICAL, VOCAL = "DA_Renegade19", "DA_Virtuosos19", "DA_Frontman19"
EARLY = "Olaf Taric Nasus Sett Kennen"


def test_only_names_in_brackets_point_somewhere(zh):
    """【X纹章】和【X】一样指着 X；说明里没提到羁绊的，才看英雄；不括起来的“真实伤害”是伤害的一种，训练假人不是英雄。"""
    said = {"a": "获得1个【古典乐纹章】、1个【女神之泪】和1个【锤石】。", "b": "获得1个【锤石】和1个【训练假人】。",
            "c": "获得1个【训练假人】。每4秒造成5%最大生命值真实伤害。", "d": "你的护卫获得20生命值。"}
    found = N.pointers(replace(zh, augments={i: Augment(i, i, desc=text) for i, text in said.items()}))
    assert found["a"] == (CLASSICAL,) and found["b"] == tuple(units("Thresh")) and not {"c", "d"} & set(found)
    assert found[SINGER] == (VOCAL,) and N.pointers(zh)[DICE] == (PUNK,)


def test_augments_are_sorted_by_what_they_give(zh):
    """送装备的、送钱和牌的、指着一个羁绊的、让队伍更能打的。提到装备、金币但不是送的不算。"""
    said = {"DA_BeltSmith1": "装备", "DA_RadiantRelic": "装备", "DA_TheTraitTree": "装备", "DA_RollingForDays": "钱和牌", "DA_ClearMind": "钱和牌",
            "DA_SliceOfLife": "钱和牌", "DA_OneTwosThree": "钱和牌", "DA_CelestialBlessingI": "战斗", "DA_TheDrop": "战斗", DICE: "羁绊"}
    found = N.sorts(zh)
    assert {i: found[i] for i in said} == said and set(found.values()) == set(N.SORTS)
    more = {"a": "没有携带任何装备的弈子们获得30护甲。", "b": "获得1个【朔极之矛】。", "c": "每获得一次击杀，就会获得1金币。", "d": "获得2个5费弈子。"}
    assert N.sorts(replace(zh, augments={i: Augment(i, i, desc=text) for i, text in more.items()})) == {"a": "战斗", "b": "装备", "c": "战斗", "d": "钱和牌"}


def test_one_game_says_what_he_got_and_whether_he_used_it(zh, table):
    """骰子王一直没用上；古典乐纹章是 3-1 拿的，4-2 换成古典乐锤石才用上；主唱那时已经有两个；第二个古典乐纹章不再算。"""
    log = Log(zh, table)(0, bar=True, stage="2-1", level=5, items=[]).board(3, EARLY)
    log(5, choice={"kind": "augment", "cards": [DICE, "DA_FourFourTime", "DA_OneTwosThree"]})(9, choice=None)(10, augments=[[DICE]])
    log(40, stage="3-1")(45, items=[CLASSIC]).board(50, EARLY)(80, stage="4-2")(82, items=[]).board(90, JAZZ)
    log(120, stage="4-3")(125, items=[CLASSIC, SINGER]).board(130, JAZZ)(160, stage="4-5").board(170, JAZZ)
    d = D.digest(build(log.rows, zh, table, 200.0)[0], zh)
    assert [(n.stage, n.source, n.kind) for n in d.nudges] == [("2-1", DICE, "augment"), ("3-1", CLASSIC, "emblem"), ("4-3", SINGER, "emblem")]
    dice, classic, singer = (zh.name(i) for i in (DICE, CLASSIC, SINGER))
    said = f"2-1 {dice}（一直没用上）、3-1 {classic}（4-2 起用上，最后还在用）、4-3 {singer}（本来就有，最后还在用）"
    assert N.nudge_text(d, zh) == said and f"  指着一个羁绊、英雄的 {said}" in D.text(d, zh).splitlines()
    assert D.to_dict(d, zh)["nudges"][1] == {"stage": "3-1", "kind": "emblem", "source": classic, "toward": ["古典乐"], "used": "4-2"}
    assert D.to_dict(d, zh)["nudges"][0]["used"] == ""


def test_following_is_compared_with_games_that_did_not_get_it(zh, table):
    """拿到古典乐纹章的两局最后都有古典乐；没拿到、那时也没有的五局里只有一局有。"""
    plain = D.digest(build(Log(zh, table)(0, bar=True, stage="2-1", level=5).board(3, EARLY).rows, zh, table, 40.0)[0], zh)
    got = lambda *stages, comp="", nudge=(): replace(  # noqa: E731
        plain, comp=comp, last="5-1", fields=tuple((s, frozenset({CLASSICAL} if on else ())) for s, on in stages), nudges=tuple(nudge))
    emblem = N.Nudge("3-1", CLASSIC, (CLASSICAL,), "emblem")
    mine = [got(("2-7", False), ("5-1", True), comp=THRESH, nudge=[emblem]) for _ in range(2)]
    others = [got(("2-7", False), ("5-1", on), comp=THRESH if on else "") for on in (True, False, False, False, False)]
    had = got(("2-7", True), ("5-1", True), nudge=[emblem])
    short = replace(got(("2-7", False)), last="2-7")                       # 3-1 以前就出局了，比不了
    (said,) = N.followed([*mine, *others, short], zh)
    assert said == ("拿到指着一个羁绊、英雄的纹章 2 次：那时场上还没有的 2 次，最后用上了 2 次（没拿到的局大约 0.4 次）；"
                    "最后的阵容就是围着它的 2 次（没拿到的局大约 0.4 次）")
    (said,) = N.followed([had, *others], zh)                               # 那时已经有它的别的局一局都没有，不比
    assert said.startswith("拿到指着一个羁绊、英雄的纹章 1 次：那时场上已经有的 1 次，最后还在用 1 次；最后的阵容就是围着它的 0 次（没拿到的局大约 0.2 次）")
    assert N.followed(others, zh) == []
