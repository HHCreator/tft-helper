"""运营（dev/economy.py）：这回合升不升级、升完搜不搜、打的时候留几块。局面是编的。"""

from __future__ import annotations

import pytest

from test_tft_coach import scene
from tft_fake import ASHE, DRAVEN, THRESH, details, planner, snap  # noqa: F401
from tft_helper.dev import economy as E
from tft_helper.dev.lineup import Swap
from vod_fake import unit, units


@pytest.fixture
def at(planner):  # noqa: F811
    """at("3-5", DRAVEN, 等级, 金币, 血量, (经验, 要多少), ……) → 这回合怎么花。"""
    def make(stage: str, comp: str, level: int, gold: int | None, health: int | None, xp=None, more=None, **how) -> E.Spend | None:
        how.setdefault("on", "Nasus KSante Galio")
        s = scene(planner, stage, level=level, gold=gold, health=health, routes=[comp], **({"xp": list(xp)} if xp else {}), **how)
        return E.spend(s, more)

    return make


def better(gain: float) -> Swap:
    """多一个位置就上古拉加斯。"""
    return Swap(units("Gragas"), (), gain, ("多开 斗士 4",))


# ---- 还输得起几次 ----------------------------------------------------------------


@pytest.mark.parametrize("health, stage, times", [
    (1, (4, 1), 0), (11, (4, 1), 0), (12, (4, 1), 1), (36, (4, 2), 3), (3, (5, 1), 0), (100, (2, 1), E.COUNTED), (None, (4, 1), None),
])
def test_how_many_more_losses(health, stage, times):
    assert E.lives(health, stage) == times


def test_rounds_without_damage_do_not_count():
    """选秀、打野怪不掉血：在这两回合和下一回合看，还输得起的一样多。"""
    assert E.lives(23, (4, 4)) == E.lives(23, (4, 5)) and E.lives(23, (4, 7)) == E.lives(23, (5, 1))


# ---- 升不升级 --------------------------------------------------------------------


def test_level_when_the_route_usually_does(at):
    due = at("3-2", DRAVEN, 5, 40, 80, (8, 20))
    assert due.up and due.xp == 12 and due.level_text.startswith("升 6 级（12 块）：走这条路的人平时 3-2 升 6")
    assert not at("3-1", DRAVEN, 5, 40, 80, (8, 20)).up
    poor = at("3-2", DRAVEN, 5, 28, 80, (8, 20))
    assert not poor.up and poor.xp == 0 and poor.level_text == "先不升：升完只剩 16 块，攒到 32 块再升 6 级"
    assert at("3-2", DRAVEN, 5, 8, 80, (8, 20)).level_text.startswith("先不升：还差 4 块")


def test_the_unit_that_goes_in_is_named(at):
    assert at("3-2", DRAVEN, 5, 40, 80, (8, 20), better(2.0)).level_text.endswith("。升了能上 古拉加斯，多开 斗士 4")


def test_plenty_of_gold_levels_early(at):
    """升完还有 40 块以上，早几回合升也不少利息。二阶段不算：那时候攒的是后面用的。"""
    assert at("4-1", THRESH, 7, 95, 80, (8, 60)).up and not at("4-1", THRESH, 7, 90, 80, (8, 60)).up
    assert not at("2-6", DRAVEN, 5, 60, 80, (4, 20)).up


def test_no_level_while_losing_in_stage_two(at):
    said = at("2-5", DRAVEN, 4, 30, 70, (2, 10), streak=-3)
    assert not said.up and said.level_text == "先不升：连输 3 回合，钱留着吃利息，三阶段再升"
    assert at("2-5", DRAVEN, 4, 30, 70, (2, 10), streak=2).up


def test_a_winning_streak_levels_for_someone_ready(at):
    early = lambda **how: at("2-3", DRAVEN, 4, 24, 100, (2, 10), **how)  # noqa: E731
    assert early(streak=3, more=better(2.0)).level_text.startswith("提前升 5 级（8 块）：连赢 3 回合")
    assert not early(streak=3).up and not early(streak=3, more=better(0.5)).up and not early(more=better(2.0)).up


def test_nearly_there(at):
    """差一两点经验：下回合自己就升了，不用花钱；有人等着上、又不少利息，就花这 4 块。"""
    assert at("3-3", THRESH, 6, 40, 80, (34, 36)).level_text == "不用花钱：下回合自己升 7 级"
    assert at("3-3", THRESH, 6, 44, 80, (32, 36), better(2.0)).up and not at("3-3", THRESH, 6, 42, 80, (32, 36), better(2.0)).up
    assert "早点多上一个人" in at("4-3", THRESH, 7, 42, 9, (56, 60), better(2.0)).level_text


def test_a_reroll_stays_until_its_keys_are_done(at, planner):  # noqa: F811
    """低费的路停在搜牌的那一级，不管多有钱；齐了才往上升。"""
    stay = at("4-1", DRAVEN, 7, 95, 80, (8, 60), copies={"Draven": 5})
    assert not stay.up and stay.level_text == "先不升，留在 7 级：3 费在这一级最好找，主 C、主坦齐了再升"
    done = {k.unit.removeprefix("DA_").removesuffix("19"): k.need for k in planner.keys(planner.snap.comp(DRAVEN))}
    up = at("4-1", DRAVEN, 7, 95, 80, (8, 60), copies=done)
    assert up.up and up.level_text.startswith("升 8 级（52 块）") and up.roll == 0 and "关键牌齐了" in up.roll_text
    assert "关键牌齐了，往上升" in at("5-3", DRAVEN, 7, 65, 80, (8, 60), copies=done).level_text


def test_nothing_to_say_without_the_numbers(at, planner):  # noqa: F811
    assert at("3-2", DRAVEN, 5, None, 80) is None and at("1-3", DRAVEN, 3, 10, 100) is None
    assert E.spend(scene(planner, "3-2", level=5, gold=30, on="")) is None                      # 手里什么都没有，列不出路
    assert at("3-2", DRAVEN, 5, 30, 80).level_text == "该升 6 级了：走这条路的人平时 3-2 升 6"        # 没看清经验：只说该不该


# ---- 搜不搜 ----------------------------------------------------------------------


def test_a_reroll_rolls_what_is_over_fifty(at):
    s = at("4-1", DRAVEN, 7, 66, 80, (8, 60), copies={"Draven": 5})
    assert (s.roll, s.keep) == (16, 50) and s.units[0] == unit("Draven")
    assert s.roll_text.startswith("拿 50 以上的 16 块搜 8 次：找 德莱文（5/9）") and "平均来" in s.roll_text
    assert at("4-1", DRAVEN, 7, 50, 80, (8, 60)).roll_text == "先不搜：留 50 块吃满利息，多出来的再搜"


@pytest.mark.parametrize("health, keep", [(45, 50), (36, 40), (25, 20), (13, 0), (3, 0)])
def test_the_less_health_the_less_is_kept(at, health, keep):
    s = at("4-2", DRAVEN, 7, 60, health, (8, 60), copies={"Draven": 5})
    assert (s.keep, s.roll, s.all_in) == (keep, 60 - keep, not keep)
    assert ("全搜，再输" in s.roll_text) == (not keep)


def test_no_rolling_below_the_level_to_roll_at(at):
    """8 级的路没到 8 级不搜；先算上升级，升完再搜。"""
    assert at("3-6", THRESH, 7, 70, 60, (8, 60)).roll_text == "不搜：到 8 级再搜 4 费"
    s = at("4-2", THRESH, 7, 72, 40, (10, 60))
    assert s.up and s.xp == 52 and s.roll_text.startswith("升完搜到剩 10 块（5 次）") and (s.roll, s.keep) == (10, 10)


def test_healthy_boards_save_for_nine(at):
    """血多的 8 级不搜，钱够了就升 9，不用等平时那回合；血少的往下搜。"""
    saving = at("4-2", THRESH, 8, 60, 70, (0, 68))
    assert saving.roll == 0 and saving.roll_text == "先不搜：血 70，够稳，攒钱升 9 级"
    assert saving.level_text == "先不升：还差 8 块，攒到 78 块再升 9 级"
    assert at("4-5", THRESH, 8, 80, 90, (0, 68)).level_text.startswith("升 9 级（68 块）：血 90，够稳，早点去找五费")
    down = at("4-2", THRESH, 8, 40, 40, (0, 68), copies={"Thresh": 2})
    assert down.roll == 30 and "成 2 星大约" in down.roll_text


def test_no_nine_while_dying(at):
    assert at("5-2", THRESH, 8, 80, 20, (0, 68)).level_text.startswith("先不升 9：血不多了，先在 8 级把")
    assert at("5-5", THRESH, 8, 80, 60, (0, 68)).up


def test_pairs_steady_a_dying_board(at):
    """没到搜牌的等级，血又不够了：先把场上的对子凑成两星。"""
    s = at("4-1", THRESH, 7, 30, 25, (0, 60), on="Nasus Braum", copies={"Braum": 2})
    assert s.units == units("Braum") and s.roll == 10 and "找 布隆（2/3）" in s.roll_text
    assert at("4-1", THRESH, 7, 30, 25, (0, 60), on="Nasus Braum").roll == 0                    # 没有对子
    assert at("4-1", THRESH, 7, 30, 9, (0, 60), on="Nasus Braum").units == units("Braum Nasus")  # 再输就出局了：只有一张的也找


def test_free_rounds_keep_the_interest(at):
    """选秀、打野怪不掉血：50 以内的留到下回合。"""
    assert at("4-7", DRAVEN, 7, 46, 15, (8, 60)).roll_text == "先不搜：这回合不掉血，钱留到下回合，多吃一次利息"
    assert at("4-7", DRAVEN, 7, 60, 15, (8, 60)).roll == 10


def test_locked_keys_are_not_searched(at):
    locked = at("4-2", THRESH, 8, 40, 40, (0, 68), sealed=units("Thresh Jhin Mel"))
    assert locked.roll == 0 and locked.roll_text.startswith("不搜：要追的还没解锁")


def test_after_the_keys_at_nine_the_rest_is_finished(at, planner):  # noqa: F811
    comp = planner.snap.comp(THRESH)
    done = {k.unit.removeprefix("DA_").removesuffix("19"): k.need for k in planner.keys(comp)}
    s = at("5-5", THRESH, 9, 50, 40, (0, 68), copies=done)
    assert s.roll and set(s.units) <= {u for u in comp.units if planner.snap.unit_cost(u) >= 4} and not set(s.units) & {k.unit for k in planner.keys(comp)}
    assert at("5-5", THRESH, 8, 50, 40, (0, 68), copies=done).roll == 0                          # 8 级先攒着升 9


def test_reroll_with_two_star_keys_rolls_at_six(at):
    assert at("3-5", ASHE, 6, 62, 80, (6, 36), copies={"Ashe": 6}).roll == 12
