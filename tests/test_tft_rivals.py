"""同行（开发者功能）：看一眼别人的羁绊栏，推他场上是谁、多半走哪条路；商店里少见的牌多半有人拿着；被抢的路往后排。
棋盘和商店是编的，不看画面。"""

from __future__ import annotations

from dataclasses import replace

import pytest

from test_tft_coach import scene
from test_vod_game import Log
from tft_fake import ASHE, DRAVEN, THRESH, details, planner, snap  # noqa: F401
from tft_helper.dev import follow as F
from tft_helper.dev import tips as T
from tft_helper.dev.coach import Coach, because
from tft_helper.dev.rivals import OTHERS, Luck, Rivals, Scouting
from tft_helper.dev.routes import Hand
from tft_helper.vod.board import TraitCount, TraitPanel
from tft_helper.vod.foes import Foe, foes
from tft_helper.vod.game import Offer
from tft_helper.vod.game import Round as Played
from tft_helper.vod.reader import Reading
from vod_fake import table, trait_panel, units, zh  # noqa: F401

JHIN, DRAVEN_, ASHE_, ANNIE = "DA_Jhin19", "DA_Draven19", "DA_Ashe19", "DA_Annie19"


@pytest.fixture(scope="module")
def scouting(planner, table) -> Scouting:  # noqa: F811
    return Scouting(planner, table)


def early(planner, comp: str, level: int) -> tuple[str, ...]:  # noqa: F811
    """走这个阵容的人，这个等级时最常见的棋盘。"""
    return F._most(planner, planner.stats[comp].early[level], level)


def foe(planner, table, comp: str, level: int, who: int = 1, stage: str = "3-2", **more) -> Foe:  # noqa: F811
    return Foe(who, stage, trait_panel(early(planner, comp, level), planner.snap, table, **more))


def test_the_traits_tell_who_is_on_the_board(planner, table, scouting):  # noqa: F811
    """羁绊栏的数字加起来只有几种组合对得上：推得出场上是谁、走哪条路。不知道他几级，差一级也推得出来。"""
    for comp, level in ((DRAVEN, 6), (ASHE, 5), (THRESH, 7)):
        for size in (level, level + 1, level - 1):
            found = scouting.guess(foe(planner, table, comp, level), size)
            assert {u for u, p in found.on.items() if p >= 0.5} == set(early(planner, comp, level)), (comp, level, size)
            assert found.comps[0][0].id == comp
    late = scouting.guess(foe(planner, table, DRAVEN, 6), 6)
    assert late.uses[DRAVEN_] > 0.7 > 0.3 > late.uses.get(JHIN, 0.0)


def test_a_row_read_wrong_or_an_emblem_does_not_hide_him(planner, table, scouting):  # noqa: F811
    seen = foe(planner, table, DRAVEN, 6)
    spare = next(t for t in planner.snap.units["DA_Olaf19"].traits if len(planner.snap.traits[t].breakpoints) > 1)
    emblem = trait_panel(early(planner, DRAVEN, 6), planner.snap, table, emblems=[spare])
    unread = replace(seen.panel, rows=(replace(seen.panel.rows[0], count=None), *seen.panel.rows[1:]))
    for panel in (emblem, unread):
        found = scouting.guess(replace(seen, panel=panel), 6)
        assert found.comps[0][0].id == DRAVEN and found.uses[DRAVEN_] > 0.7
    assert scouting.guess(Foe(1, "3-2", TraitPanel((TraitCount("DA_Nobody", 3, True),))), 6) is None            # 说不通的就不猜


def test_who_was_not_looked_at_counts_as_usual(planner, table, scouting):  # noqa: F811
    """一家在用他，别的六家没看过：一家，加上平时的七分之六。看过的都没用，就比平时少。"""
    usual = planner.usually(DRAVEN_)
    assert scouting.look([], 6, "3-2").count == {}
    one = scouting.look([foe(planner, table, DRAVEN, 6)], 6, "3-3")
    assert one.fresh == 1 and one.count[DRAVEN_] == pytest.approx(one.guesses[0].uses[DRAVEN_] + usual * 6 / 7, abs=0.03)
    assert one.using(DRAVEN_) == (1, 0) and one.using(JHIN) == (0, 0)
    none = scouting.look([foe(planner, table, THRESH, 7, who=k, stage="4-1") for k in range(OTHERS)], 7, "4-1")
    assert none.fresh == OTHERS and none.count[DRAVEN_] < usual / 2


def test_old_looks_fade(planner, table, scouting):  # noqa: F811
    seen = [foe(planner, table, DRAVEN, 6, stage="3-1")]
    counts = [scouting.look(seen, 6, now).count[DRAVEN_] for now in ("3-2", "3-5", "4-1", "4-3", "5-6")]
    assert counts[0] == counts[1] > counts[2] > counts[3] > counts[4]
    assert scouting.look(seen, 6, "4-3").fresh == 0


def shops(seen: int, batches: int, unit: str = DRAVEN_, level: int = 7) -> list[Played]:
    rows = [Offer(float(k), "roll", (unit if k < seen else "DA_Nasus19", "DA_Kennen19", "DA_Ekko19", "", None), level) for k in range(batches)]
    return [Played("4-1", 0.0, 60.0, level=level, offers=rows)]


def test_a_card_that_never_shows_up_is_probably_taken(planner, scouting):  # noqa: F811
    """搜了三十次一张都没见到，多半有人拿着；见到的够多，就是没什么人拿。"""
    usual = planner.usually(DRAVEN_)
    dry, rich = (scouting.look([], 7, "4-2", shops(n, 30)) for n in (0, 8))
    assert dry.lucks[DRAVEN_].rare and dry.lucks[DRAVEN_].seen == 0 and dry.lucks[DRAVEN_].shops == 30
    assert dry.count[DRAVEN_] > usual + 0.3 > usual > rich.count[DRAVEN_] and not rich.lucks[DRAVEN_].rare
    few = scouting.look([], 7, "4-2", shops(0, 4))
    assert not few.lucks[DRAVEN_].rare and few.count[DRAVEN_] == pytest.approx(usual, abs=0.2)                 # 才搜几次，看不出来
    assert scouting.look([], 5, "3-1", shops(0, 30, level=5)).lucks == {}                                     # 低等级的概率没有，不算
    still = [replace(r, offers=[replace(o, kind="still") for o in r.offers]) for r in shops(0, 30)]
    assert scouting.look([], 7, "4-2", still).lucks == {}


def test_shops_do_not_argue_with_what_was_seen(planner, table, scouting):  # noqa: F811
    """亲眼看到两家在用，才搜了几次就碰巧见到两张，也还是两家。"""
    seen = [foe(planner, table, DRAVEN, 6, who=k) for k in (1, 2)]
    sure = sum(g.uses[DRAVEN_] for g in scouting.look(seen, 6, "3-2").guesses)
    lucky = scouting.look(seen, 6, "3-3", shops(2, 5))
    assert sure > 1.4 and lucky.count[DRAVEN_] > sure - 0.2
    assert scouting.look([], 6, "3-3", shops(2, 5)).count[DRAVEN_] < planner.usually(DRAVEN_)


def test_contested_means_more_than_usual(planner):  # noqa: F811
    """平时就有一家左右在用的不算有人抢，比平时多出半家以上才算。"""
    for unit in (DRAVEN_, JHIN, "DA_Mel19"):
        usual = planner.usually(unit)
        assert not planner.crowded(Hand(rivals={unit: usual + 0.4})) and planner.crowded(Hand(rivals={unit: usual + 1})) == {unit}


def test_being_contested_costs_a_reroll_much_more(planner):  # noqa: F811
    """追三星的多一家同行差得多，找四费的差得少；主坦被抢也算；手里没几张时也看得出来，已经有很多张了才不怕。"""
    ashe, thresh = planner.snap.comp(ASHE), planner.snap.comp(THRESH)
    cost = lambda comp, **more: planner.contest(comp, Hand(**more))  # noqa: E731
    both = {k.unit: 1.0 for k in (*planner.keys(ashe), *planner.keys(thresh))}
    assert cost(ashe, rivals=both) > 2 * cost(thresh, rivals=both) > 0
    assert planner.tank(ashe) == ANNIE and planner.tank(thresh) == "DA_Thresh19"
    assert cost(ashe) == 0.0 == cost(ashe, rivals={JHIN: 3.0})                                                # 没看过的按平时算；抢别的不要紧
    assert cost(ashe, rivals={ANNIE: 2.0}) > 0.3                                                              # 只抢主坦也差
    none, few, many = (cost(ashe, rivals={ASHE_: 2.0}, copies={ASHE_: n}) for n in (0, 5, 8))
    assert none == few > 0.5 and many < few / 2
    assert cost(ashe, rivals=dict.fromkeys(both, 0.0)) < 0                                                    # 没人抢，比平时好


def test_a_contested_route_steps_back(planner):  # noqa: F811
    """手里的东西一样指着它，有两家在抢就不当首选了；换的理由说得出是谁被抢。"""
    hand = Hand(built={"DA_InfinityEdge": 1, "DA_LastWhisper": 1}, copies={DRAVEN_: 2}, on=frozenset(units("Nasus Kennen Olaf Kaisa Vayne")), now=(3, 5))
    calm, crowded = F.follow(planner, hand), F.follow(planner, taken := replace(hand, rivals={DRAVEN_: 2.0}))
    assert calm.pick.comp.id == DRAVEN and crowded.pick.comp.id != DRAVEN
    mine = next((r for r in crowded.routes if r.comp.id == DRAVEN), None)
    assert mine is None or mine.crowd > 0.3 and mine.place == pytest.approx(mine.comp.avg + mine.crowd)
    said = because(planner, hand, taken, planner.snap.comp(DRAVEN), crowded.pick)
    assert "德莱文" in said and "有人抢" in said


def test_late_routes_mind_contest_less(planner):  # noqa: F811
    """追三星的照差几名全扣；打到后期的几条路还能换着走，只扣一点。"""
    for comp, share in ((DRAVEN, 1.0), (ASHE, 1.0), (THRESH, F.LATE_CROWD)):
        comp = planner.snap.comp(comp)
        hand = Hand(rivals={k.unit: 2.0 for k in planner.keys(comp)}, now=(3, 5))
        assert planner.contest(comp, hand) > 0
        assert F.points(planner, hand, comp)["同行"] == pytest.approx(-F.ALWAYS["同行"] * share * planner.contest(comp, hand))


def test_the_latest_look_at_each_player_counts(planner, table):  # noqa: F811
    panel = trait_panel(early(planner, DRAVEN, 5), planner.snap, table)
    value = {"rows": [[r.trait, r.count, r.active] for r in panel.rows], "hidden": 0, "missing": 0}
    other = {**value, "rows": value["rows"][:2], "hidden": 1}
    rows = [Reading(1, "stage", "3-1"), Reading(5, "foe", {"who": 0, **value}), Reading(8, "foe", {"who": 1, **value}),
            Reading(40, "stage", "3-2"), Reading(50, "foe", {"who": 0, **other})]
    assert foes(rows) == (Foe(0, "3-2", TraitPanel(panel.rows[:2], 1, 0)), Foe(1, "3-1", panel))
    assert foes(rows[:3]) == (Foe(1, "3-1", panel), Foe(0, "3-1", panel)) and foes(rows[:1]) == ()


def test_reminded_to_look_around_before_settling(planner):  # noqa: F811
    """开始定阵的前后一回合提醒；最近看过四家就不说了。"""
    said = lambda s: [t for t in T.tips(s) if t.kind == "同行"]  # noqa: E731
    on = dict(copies={"Ashe": 4}, routes=[ASHE, THRESH])
    tip, = said(scene(planner, "3-1", **on))
    assert "艾希、安妮" in tip.text and "追三星的最怕有人抢" in tip.text and tip.units == (ASHE_, ANNIE)
    assert not said(scene(planner, "2-5", **on)) and not said(scene(planner, "3-5", **on))
    assert "追三星" not in said(scene(planner, "4-2", routes=[THRESH]))[0].text
    half, enough = (replace(scene(planner, "3-2", **on), rivals=Rivals(fresh=n)) for n in (2, 4))
    assert said(half)[0].text.startswith("只看过 2 家，再点几个头像看看") and not said(enough)
    some, none = (replace(scene(planner, "3-2", **on), rivals=Rivals(guesses=(None,) * 7, fresh=n)) for n in (1, 0))      # 上面写着看过 7 家：别当成没看过
    assert said(some)[0].text.startswith("只有 1 家是最近看的，再点几个头像看看")
    assert said(none)[0].text.startswith("有几回合没看别人了，再点几个头像看看：艾希、安妮 有没有人在用。")


def test_the_first_choice_moves_after_looking_around(zh, planner, table):  # noqa: F811
    """看了两家都在用德莱文、布隆：首选换掉，写清楚是有人抢；没看以前按平时算。"""
    def board(comp: str, level: int, who: int) -> dict:
        found = foe(planner, table, comp, level).panel
        return {"who": who, "rows": [[r.trait, r.count, r.active] for r in found.rows], "hidden": found.hidden, "missing": 0}

    log = Log(zh, table)(0, stage="3-3", bar=True, level=6, gold=30, health=[60, 4], items=["DA_InfinityEdge"])
    log.shop(1, "Draven Draven Draven - -", 30).shop(2, "- Draven Draven - -", 27).shop(3, "- - Draven - -", 24).shop(4, "- - - - -", 21)
    log.board(10, "Draven Kaisa Vayne Nasus Samira")
    log(60, stage="3-4")(70, bar=False)(71, foe=board(DRAVEN, 6, 0))(74, foe=board(DRAVEN, 5, 1))(80, bar=True)(130, stage="3-5")
    coach = Coach(planner)
    views = {}
    for t in (12.0, 65.0, 82.0, 136.0):
        while log.rows and log.rows[0].t <= t:
            coach.feed(log.rows.pop(0))
        views[t] = coach.look(t)
    assert views[65.0].pick.comp.id == DRAVEN and views[65.0].rivals.count == {} == dict(views[65.0].now.hand.rivals)
    after = views[82.0]
    assert after.rivals.fresh == 2 and after.now.hand.rivals[DRAVEN_] > 1.5 and after.rivals.using(DRAVEN_)[0] == 2
    assert after.pick.comp.id != DRAVEN and "德莱文" in after.why and "有人抢" in after.why and after.since == "3-4"
    assert views[136.0].pick.comp.id == after.pick.comp.id
    assert Luck(DRAVEN_, 0, 5.0, 40).rare and not Luck(DRAVEN_, 0, 2.0, 40).rare
