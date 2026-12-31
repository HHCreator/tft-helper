"""录像识别：用羁绊栏的数字反推棋盘上是谁。"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace

import pytest

from vod_fake import en, table, trait_panel, unit, units, zh  # noqa: F401 — zh / en / table 是 fixture
from tft_helper.vod import board as B
from tft_helper.vod.board import Clue, TraitCount, TraitPanel, TraitTable, candidates, solve_game


def clue(board, snap, table, *, bought=(), size=None, emblems=(), known=None, stars=None, maybe=(), sure=(), spare=None):
    panel = trait_panel(board, snap, table, emblems=emblems, stars=stars)
    return Clue(((panel, 1.0),), size or len(board), Counter(bought), tuple(emblems if known is None else known), tuple(maybe), tuple(sure), spare)


def test_table_knows_the_special_traits(zh, table):
    assert "DA_KDA19" in table.starred                  # 数星级，不数人
    assert table.starred == {"DA_KDA19"}
    assert unit("Thresh") in table.units and table.cost[unit("Thresh")] == 4
    assert all(table.units.values())                    # 没有羁绊的（召唤物之类）不算
    assert table.same_name(unit("Thresh")) == (unit("Thresh"),)


def test_every_real_comp_can_be_recovered_from_its_trait_panel(zh, table):
    """五套真实阵容：只给羁绊栏、人数和买过的牌，要能推回原样。"""
    for comp in zh.comps:
        board = [u for u in comp.units if u in table.units]
        out = solve_game([clue(board, zh, table, bought=board)], table)[0]
        assert out is not None and set(out.units) == set(board), comp.name


def test_one_unreadable_trait_row_is_not_the_end(zh, table):
    """羁绊栏有一行名字没认出来（可能是激活的）：靠其他几行和买过的牌照样推得出来。"""
    for comp in zh.comps:
        board = [u for u in comp.units if u in table.units]
        whole = trait_panel(board, zh, table)
        for k in range(len(whole.rows)):
            panel = TraitPanel(whole.rows[:k] + whole.rows[k + 1:], whole.hidden, missing=1)
            out = solve_game([Clue(((panel, 1.0),), len(board), Counter(board))], table)[0]
            assert out is not None and set(out.units) == set(board), (comp.name, whole.rows[k])


def test_units_come_back_from_high_cost_to_low(zh, table):
    out = solve_game([clue(units("Nasus Thresh KSante"), zh, table, bought=units("Nasus Thresh KSante"))], table)[0]
    assert out.units == units("Thresh KSante Nasus")


def test_same_traits_are_told_apart_by_when_they_were_bought(zh, table):
    """塔里克（1 费）和扎克（4 费）羁绊一模一样：前面一直是塔里克，大搜一波又接着买扎克以后，应该换成扎克。"""
    early = units("Taric Annie Ashe Nasus")
    late = units("Zac Mel Vladimir Thresh Jhin Galio Lucian")
    clues = [clue(early, zh, table, bought=early)] + [clue(early, zh, table) for _ in range(3)]
    clues += [clue(late, zh, table, bought=late), clue(late, zh, table, bought=units("Zac")), clue(late, zh, table)]
    out = solve_game(clues, table)
    assert unit("Taric") in out[0].units and unit("Taric") in out[3].units
    for guess in out[4:]:
        assert unit("Zac") in guess.units and unit("Taric") not in guess.units


def test_unclear_twins_are_reported_as_doubtful(zh, table):
    """7 级时两个都可能刷出来，又都没见买过：说不清是谁，把握要低，不能装作确定。"""
    rest = units("Nasus Mel Thresh Jhin Galio")
    out = solve_game([clue((*rest, unit("Taric")), zh, table, bought=rest)], table)[0]
    assert not out.sure
    assert len(out.doubtful()) == 1 and out.doubtful()[0] in (unit("Taric"), unit("Zac"))
    # 2 级时 4 费的扎克还刷不出来，那就是塔里克
    small = solve_game([clue(units("Taric Nasus"), zh, table, bought=units("Nasus"))], table)[0]
    assert small.sure and unit("Taric") in small.units


def test_a_unit_never_bought_can_still_be_on_the_board(zh, table):
    """野怪掉的、选秀拿的：没有买牌记录，但羁绊栏说得很清楚。"""
    board = units("Olaf Sett Amumu")
    out = solve_game([clue(board, zh, table, bought=units("Olaf Sett"))], table)[0]
    assert set(out.units) == set(board)


def test_emblems_count_as_one_more_member(zh, table):
    board = units("Thresh Jhin Mel Galio KSante Nasus")
    worn = ("DA_Mosher19",)
    seen = solve_game([clue(board, zh, table, bought=board, emblems=worn)], table)[0]
    assert set(seen.units) == set(board) and seen.emblems == worn
    # 没见过这个纹章也推得出来
    guessed = solve_game([clue(board, zh, table, bought=board, emblems=worn, known=())], table)[0]
    assert set(guessed.units) == set(board) and guessed.emblems == worn


def test_star_counting_trait_is_not_read_as_head_count(zh, table):
    """K/DA 写着 5，可能只是两个英雄（两星 + 三星）。"""
    board = units("Evelynn Gragas Nasus")
    stars = {unit("Evelynn"): 2, unit("Gragas"): 3}
    out = solve_game([clue(board, zh, table, bought=board, stars=stars)], table)[0]
    assert set(out.units) == set(board)


def test_unread_counts_only_loosen_the_search(zh, table):
    board = units("Thresh Jhin KSante Nasus")
    panel = trait_panel(board, zh, table)
    blind = TraitPanel(tuple(TraitCount(r.trait, None, r.active) for r in panel.rows), panel.hidden)
    out = solve_game([Clue(((blind, 1.0),), 4, Counter(board))], table)[0]
    assert set(out.units) == set(board)


def test_hidden_rows_may_be_active_when_all_nine_are(zh, table):
    """激活的羁绊超过 9 个时，“3+”里也有激活的，不能当成都没激活。"""
    board = units("Thresh Galio KSante Rell Smeech Swain Vladimir Zeri Nasus")
    panel = trait_panel(board, zh, table)
    assert all(r.active for r in panel.rows) and panel.hidden
    found = candidates(panel, table, size=len(board), owned=board)
    assert frozenset(board) in {c.units for c in found}


def test_quick_answers_are_the_same_and_remembered(zh, table, monkeypatch):
    """正在打的时候用的快算法：平常的羁绊栏算出来一样；同一份再看一眼，直接用上次的。"""
    quick = TraitTable.from_snapshot(zh, quick=True)
    for comp in zh.comps:
        board = [u for u in comp.units if u in table.units]
        ask = lambda t, weight=1.0: candidates(trait_panel(board, zh, table), t, size=len(board), owned=board, weight=weight)  # noqa: E731
        assert ask(quick) == ask(table) and quick.known
        with monkeypatch.context() as m:
            m.setattr(B, "_search", None)
            assert ask(quick, 0.25) == [replace(c, weight=c.weight / 4) for c in ask(quick)]


def test_quick_gives_up_when_the_panel_says_nothing(zh, table, monkeypatch):
    """数字一个都没读出来、栏底又挡着：什么组合都对得上，看够 QUICK_LOOKS 次就停，不会算上十几秒。"""
    blind = TraitPanel(tuple(TraitCount(t, None, True) for t in list(table.first)[:9]), covered=True)
    looks, search = [], B._search
    monkeypatch.setattr(B, "QUICK_LOOKS", 5000)
    monkeypatch.setattr(B, "_search", lambda *a: (search(*a), looks.append(a[-1][0]))[0])
    candidates(blind, TraitTable.from_snapshot(zh, quick=True), size=8, owned=units("Olaf Sett Nasus Taric Mel"))
    assert looks and all(x > 0 for x in looks[:-1]) and looks[-1] > -500


def test_rounds_without_a_panel_are_skipped(zh, table):
    board = units("Olaf Sett Nasus")
    out = solve_game([None, clue(board, zh, table, bought=board), None, clue(board, zh, table)], table)
    assert out[0] is None and out[2] is None
    assert set(out[1].units) == set(out[3].units) == set(board)
    assert solve_game([], table) == [] and solve_game([None], table) == [None]


def test_impossible_panel_gives_no_answer(zh, table):
    panel = TraitPanel((TraitCount("DA_Amumu19_UniqueTrait", 1, True), TraitCount("DA_Virtuosos19", 9, True)))
    assert solve_game([Clue(((panel, 1.0),), 2)], table) == [None]


def test_maybe_bought_is_better_than_never_seen(zh, table):
    """刷新太快、不知道买的是哪张：两个候选里正好有一个对得上。"""
    board = units("Taric Nasus")
    out = solve_game([clue(board, zh, table, bought=units("Nasus"), maybe=units("Taric Galio"))], table)[0]
    assert unit("Taric") in out.units


def test_table_from_a_snapshot_without_traits():
    from tft_helper.data.snapshot import Snapshot

    empty = Snapshot("TFTSet19", "Set 19", "19.2b", "zh_cn", 0, 0)
    assert TraitTable.from_snapshot(empty).units == {}


@pytest.mark.parametrize("size", [6, 8])
def test_wrong_team_size_does_not_break_the_answer(zh, table, size):
    """人数读错一个，羁绊栏对得上的还是那一套。"""
    board = units("Thresh Jhin Mel Galio KSante Nasus Lucian")
    out = solve_game([clue(board, zh, table, bought=board, size=size)], table)[0]
    assert set(out.units) == set(board)


# ---- 看到了头像 ----------------------------------------------------------------


def test_a_seen_face_settles_which_twin_it_is(zh, table):
    """塔里克和扎克羁绊一样，光看羁绊栏分不清；伤害统计里看到了扎克，就是扎克，没见他买过也一样。"""
    rest = units("Nasus Mel Thresh Jhin Galio KSante")
    out = solve_game([clue((*rest, unit("Zac")), zh, table, bought=rest, sure=units("Zac Thresh"))], table)[0]
    assert set(out.units) == {*rest, unit("Zac")} and out.sure and out.agrees
    assert set(out.seen) == set(units("Zac Thresh"))


def test_the_rest_of_the_board_is_still_worked_out(zh, table):
    """伤害统计没显示全：没看到的照样由羁绊栏和买过的牌补上。"""
    for comp in zh.comps:
        board = [u for u in comp.units if u in table.units]
        out = solve_game([clue(board, zh, table, bought=board, sure=board[::2])], table)[0]
        assert set(out.units) == set(board) and out.agrees and set(out.seen) == set(board[::2]), comp.name


def test_ocean_song_is_not_lit_by_one_or_two(zh, table):
    """海之歌几个人一档，名字说明里写的是占位的 0，其实 3 个人才亮：两个人时没亮，人数又看不清，也推得出来。"""
    assert zh.traits["DA_OceanSong19"].breakpoints == (3, 5, 6)
    board = units("Nasus Mel Thresh Jhin Galio Ashe Renekton")
    whole = trait_panel(board, zh, table)
    rows = tuple(TraitCount(r.trait, None, False) if r.trait == "DA_OceanSong19" else r for r in whole.rows)
    assert TraitCount("DA_OceanSong19", 2, False) in whole.rows and whole.hidden == 0
    out = solve_game([Clue(((TraitPanel(rows, whole.hidden), 1.0),), 7, Counter(board))], table)[0]
    assert set(out.units) == set(board) and out.agrees


def test_a_trait_beyond_the_nine_rows_may_be_ocean_song(zh, table):
    """没亮的海之歌排到了 9 行以外：没看到他的头像，也推得出塔里克，不会当成亮着的不可能被藏起来、换成别人。"""
    board = units("Nasus Mel Thresh Jhin Galio KSante Taric")
    whole = trait_panel(board, zh, table)
    assert whole.hidden == 1 and "DA_OceanSong19" not in {r.trait for r in whole.rows}
    for sure in ((), units("Taric Nasus Mel Jhin Galio KSante"), units("Nasus Mel Jhin Galio KSante")):
        out = solve_game([Clue(((whole, 1.0),), 7, Counter(board), sure=sure)], table)[0]
        assert set(out.units) == set(board) and out.agrees


def test_a_misread_trait_count_does_not_hide_a_seen_face(zh, table):
    """羁绊栏有一行的人数读错了，和看到的英雄对不上：信看到的，其余几行照样用。"""
    board = units("Thresh Jhin Mel Galio KSante Nasus")
    whole = trait_panel(board, zh, table)
    k = next(i for i, r in enumerate(whole.rows) if r.count and r.count >= 2)
    trait, less = whole.rows[k].trait, whole.rows[k].count - 1
    wrong = TraitCount(trait, less, less >= table.first[trait])
    panel = TraitPanel((*whole.rows[:k], wrong, *whole.rows[k + 1:]), whole.hidden)
    seen = [u for u in board if wrong.trait in table.units[u]]
    out = solve_game([Clue(((panel, 1.0),), len(board), Counter(board), sure=tuple(seen))], table)[0]
    assert set(out.units) == set(board) and not out.agrees


def test_only_the_seen_faces_are_left_when_nothing_fits(zh, table):
    """整个羁绊栏都是别的东西：只剩看到的英雄，并且说明对不上。"""
    panel = TraitPanel((TraitCount("DA_Amumu19_UniqueTrait", 1, True), TraitCount("DA_Virtuosos19", 9, True)))
    out = solve_game([Clue(((panel, 1.0),), 3, sure=units("Thresh Nasus"))], table)[0]
    assert out.units == units("Thresh Nasus") and not out.agrees and set(out.seen) == set(out.units)


def test_a_seen_face_helps_the_rounds_around_it(zh, table):
    """这回合看到了，前后几回合没看到的也跟着清楚：没买过的英雄，看到一次就算有来源。"""
    board = units("Nasus Mel Thresh Jhin Galio KSante Zac")
    rest = [u for u in board if u != unit("Zac")]
    out = solve_game([clue(board, zh, table, bought=rest), clue(board, zh, table, sure=units("Zac")), clue(board, zh, table)], table)
    assert all(unit("Zac") in guess.units and unit("Taric") not in guess.units for guess in out)


def test_the_next_look_says_who_may_already_be_there(zh, table):
    """没看到伤害统计的回合，板凳上的人也能凑出同样的羁绊栏：下一回合看到了没见他买过的伊莉丝，这回合多半就已经是她。"""
    before = units("Annie Evelynn KSante Yasuo Illaoi Swain")
    after = [unit("Elise") if u == unit("Annie") else u for u in before]
    bought = [*before, *units("Ekko Galio Mel Thresh Braum")]
    clues = [clue(before, zh, table, bought=bought * 3, sure=before, spare=0), clue(after, zh, table), clue(after, zh, table, sure=after, spare=0)]
    assert [set(out.units) for out in solve_game(clues, table)] == [set(before), set(after), set(after)]


def test_three_emblems_when_everyone_was_seen(zh, table):
    """伤害统计里一个不少都看到了：羁绊栏里多出来的三样都是没见过的纹章，不添人，也不算和羁绊栏对不上。"""
    board, extra = units("Olaf Taric Nasus Sett"), []
    for trait in sorted({t for x in table.units.values() for t in x} - {t for u in board for t in table.units[u]} - table.loose - table.starred):
        if sum(trait in x for x in table.units.values()) > 1 and len(extra) < 3:
            shown = {row.trait for row in trait_panel(board, zh, table, emblems=[*extra, trait]).rows}
            extra += [trait] if shown >= {*extra, trait} else []                              # 一页只有 9 行，挑看得见的
    extra = tuple(extra)
    whole = clue(board, zh, table, emblems=extra, known=(), sure=board, spare=0)
    later = clue(board, zh, table, emblems=extra, known=())                                   # 后面一回合没看到伤害统计
    for out in solve_game([whole, later, whole], table):
        assert out.units == tuple(sorted(board, key=lambda u: (-table.cost[u], u))) and len(extra) == 3 and out.emblems == extra and out.agrees
    parts = [clue(board, zh, table, bought=board, emblems=extra, known=(), sure=[u for u in board if u != gone], spare=1) for gone in board]     # 每回合漏看一个
    assert all(set(out.units) == set(board) and out.agrees for out in solve_game(parts, table))


def test_a_misread_number_is_not_ten_emblems(zh, table):
    """羁绊栏的 3 读成了 13：不是多了十枚纹章，照看到的英雄写，标成对不上。"""
    board = units("Olaf Taric Nasus Sett Kennen")
    panel = trait_panel(board, zh, table)
    wrong = replace(panel, rows=tuple(replace(row, count=13) if row.trait == "DA_Juggernaut19" else row for row in panel.rows))
    out = solve_game([Clue(((wrong, 1.0),), len(board), sure=tuple(board), spare=0)], table)[0]
    assert set(out.units) == set(board) and not out.emblems and not out.agrees


def test_the_bottom_of_the_panel_is_covered(zh, table):
    """羁绊多于 9 个，“还有几条”又被聊天挡住：不能当成一条也没有，看没看到伤害统计都要推得出来。"""
    board = units("Jhin Mel Galio Nasus Lucian Olaf Taric Zac Annie")
    whole = trait_panel(board, zh, table)
    assert whole.hidden
    cut = ((replace(whole, hidden=0, covered=True), 1.0),)
    for spare, sure in ((0, board), (1, board[1:]), (None, ())):
        out = solve_game([Clue(cut, len(board), dict.fromkeys(board, 1), sure=tuple(sure), spare=spare)], table)[0]
        assert set(out.units) == set(board) and out.agrees and not out.emblems


def test_a_lit_unique_trait_means_the_champion_is_there(zh, table):
    """羁绊栏里亮着一个人独有的羁绊，伤害统计里没有他：是换了头像没认出来（升级以后的萨勒芬妮），他在场，不是对不上。

    羁绊栏是换人以前的，加上他也说不通，就照看到的来。"""
    others, star, other = units("Olaf Taric Nasus Sett"), unit("Amumu"), unit("Kennen")
    lit = ((trait_panel([*others, star], zh, table), 1.0),)
    for spare in (0, 1):
        assert all(set(out.units) == {*others, star} and out.agrees and not out.emblems
                   for out in solve_game([Clue(lit, 5, sure=tuple(others), spare=spare)] * 2, table))
    out = solve_game([Clue(lit, 5, sure=(*others, other), spare=0)], table)[0]
    assert set(out.units) == {*others, other} and not out.agrees


def test_a_lit_trait_with_too_small_a_number(zh, table):
    """羁绊亮着，数字却不到第一档：是没读准（金色的 16 读成 1），当成不知道是几，不是对不上，也不拿去凑纹章。"""
    board = units("Thresh Jhin Mel Galio KSante Nasus")
    whole = trait_panel(board, zh, table)
    k, row = next((i, r) for i, r in enumerate(whole.rows) if r.active and table.first[r.trait] >= 2)
    panel = replace(whole, rows=(*whole.rows[:k], replace(row, count=1), *whole.rows[k + 1:]))
    for sure, spare in ((board, 0), (board[1:], 1)):
        out = solve_game([Clue(((panel, 1.0),), 6, Counter(board), sure=tuple(sure), spare=spare)], table)[0]
        assert set(out.units) == set(board) and out.agrees and not out.emblems


def test_a_grey_row_does_not_put_its_champion_on_the_board(zh, table):
    """名单不全的羁绊（合奏）写着 1/3、灰的：不能因为名单里只有娑娜，就当她在场。"""
    loose = replace(table, units={**table.units, "DA_Sona19": frozenset({"DA_Collab19", "DA_Sona19_UniqueTrait"})}, cost={**table.cost, "DA_Sona19": 5},
                    first={**table.first, "DA_Collab19": 3, "DA_Sona19_UniqueTrait": 1}, loose={*table.loose, "DA_Collab19"})
    board = units("Olaf Taric Nasus Sett")
    panel = trait_panel(board, zh, table)
    for active in (False, True):
        rows = (*panel.rows[:8], TraitCount("DA_Collab19", 3 if active else 1, active))
        out = solve_game([Clue(((replace(panel, rows=rows, covered=True, hidden=0), 1.0),), 4, sure=board, spare=0)], loose)[0]
        assert set(out.units) == set(board) and out.agrees


def test_a_changed_name_of_a_unique_trait(zh, table):
    """独特羁绊升级以后换了名字：还是那一个人的。"""
    named = replace(table, alias={**table.alias, "DA_Amumu19_Later": "DA_Amumu19_UniqueTrait"})
    others, star = units("Olaf Taric Nasus Sett"), unit("Amumu")
    panel = trait_panel([*others, star], zh, table)
    later = replace(panel, rows=tuple(replace(row, trait="DA_Amumu19_Later") if row.trait == "DA_Amumu19_UniqueTrait" else row for row in panel.rows))
    assert later != panel
    out = solve_game([Clue(((later, 1.0),), 5, sure=tuple(others), spare=0)], named)[0]
    assert set(out.units) == {*others, star} and out.agrees
