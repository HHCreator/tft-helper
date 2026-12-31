"""运营（dev/economy.py）：这回合升不升级、升完搜不搜、打的时候留几块。局面是编的。"""

from __future__ import annotations

from dataclasses import replace

import pytest

from test_tft_coach import scene
from tft_fake import ASHE, DRAVEN, THRESH, details, planner, snap  # noqa: F401
from tft_helper.dev import economy as E
from tft_helper.dev.lineup import Swap
from vod_fake import unit, units


@pytest.fixture
def at(planner):  # noqa: F811
    """at("3-5", DRAVEN, 等级, 金币, 血量, (经验, 要多少), ……) → 这回合怎么花。"""
    def make(stage: str, comp: str, level: int, gold: int | None, health: int | None, xp=None, more=None, before=None, **how) -> E.Spend | None:
        how.setdefault("on", "Nasus KSante Galio")
        s = scene(planner, stage, level=level, gold=gold, health=health, routes=[comp], **({"xp": list(xp)} if xp else {}), **how)
        return E.spend(s, more, before)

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
    assert at("4-1", DRAVEN, 7, 49, 80, (8, 60)).roll_text == "先不搜：攒到 50 块吃满利息，多出来的再搜"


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


def test_a_unit_on_the_board_is_at_least_one_card(at):
    """野怪掉的、选秀拿的没见他买过，在场上就有一张；打的时候看到已经两星的不用再找。"""
    dying = lambda **have: at("4-1", THRESH, 7, 30, 9, (0, 60), on="Nasus Braum", copies=have)  # noqa: E731
    assert "找 布隆（1/3）、内瑟斯（1/3）" in dying(Braum=0, Nasus=0).roll_text
    done = dying(Braum=3, Nasus=3)
    assert not done.rolling and done.roll_text == "不搜：到 8 级再搜 4 费"                       # 快出局了，不说攒利息


# ---- 两句话要说到一块去 ------------------------------------------------------------


def test_saving_for_a_level_and_rolling_do_not_go_together(at):
    """说了搜牌，就不再说攒到几块升级：8 级往下搜主 C 的，和 7 级快出局先稳血的。"""
    down = at("5-5", THRESH, 8, 40, 60, (0, 68), copies={"Thresh": 2})
    assert down.rolling and down.level_text == "先不升 9：先在 8 级把 烬 凑到 2 星"
    dying = at("4-2", THRESH, 7, 30, 9, (0, 60), on="Nasus Braum")
    assert dying.rolling and dying.level_text == "先不升 8：血不够了，先在 7 级搜稳"
    assert "攒到" in at("4-2", THRESH, 7, 30, 80, (0, 60), on="Nasus Braum").level_text


def test_a_weak_board_rolls_at_eight(planner):  # noqa: F811
    """平时到 9 级才搜的路，血不多了，在 8 级就把关键牌搜出来：不能一句说先在 8 级凑，一句说到 9 级再搜。"""
    def nine(health: int) -> E.Spend:
        s = scene(planner, "5-1", on="Nasus KSante Galio", level=8, gold=40, health=health, routes=[THRESH], xp=[0, 68])
        return E.spend(replace(s, routes=(replace(s.routes[0], level=9),)))

    weak = nine(35)
    assert weak.level_text.startswith("先不升 9：血不多了，先在 8 级把 ") and weak.rolling and weak.roll_text.startswith("搜到剩 10 块")
    assert nine(90).roll_text.startswith("不搜：到 9 级再搜")


def test_no_rolling_right_before_the_level_to_roll_at(at):
    """血不多了，可是下回合就升得起 8 级：先留着，到了 8 级再搜；升不起的，先把对子搜出来。"""
    pair = dict(on="Nasus Braum", copies={"Braum": 2})
    soon = at("4-1", THRESH, 7, 44, 25, (24, 60), **pair)
    assert not soon.rolling and soon.roll == 0 and soon.roll_text == "先不搜：钱留着，下回合升 8 级再搜"
    short = at("4-2", THRESH, 7, 43, 25, (24, 60), **pair)
    assert short.level_text == "先不升：升完只剩 7 块，下回合再升 8 级" and short.roll_text == soon.roll_text
    assert at("4-1", THRESH, 7, 36, 25, (24, 60), **pair).rolling
    assert at("4-1", THRESH, 7, 44, 9, (24, 60), **pair).rolling                                # 再输就出局了，等不到下回合


# ---- 一回合里不来回改口 --------------------------------------------------------------


def test_what_was_said_holds_for_a_few_gold(at):
    """说了升级，买了一两张牌、差几块，还是升；没说过的，差一块也先不升。"""
    plan = dict(health=80, xp=(8, 20))
    said = at("3-2", DRAVEN, 5, 33, **plan)
    assert said.up and at("3-2", DRAVEN, 5, 26, before=said, **plan).up
    assert not at("3-2", DRAVEN, 5, 26, **plan).up and not at("3-2", DRAVEN, 5, 23, before=said, **plan).up
    bit = lambda gold, before=None: at("3-3", THRESH, 6, gold, 80, (32, 36), better(2.0), before)  # noqa: E731
    first = bit(44)
    assert first.up and not bit(42).up and bit(42, first).up and bit(4, first).up and not bit(3, first).up


def test_done_rolling_means_done(at):
    """搜到要留的那几块就停。卖了一张多两块，不又叫人搜；多出十块来才再说。"""
    roll = lambda gold, before=None: at("4-2", DRAVEN, 7, gold, 25, (8, 60), copies={"Draven": 5}, before=before)  # noqa: E731
    going = roll(26)
    assert going.rolling and roll(22, going).rolling
    stop = roll(21, going)
    assert not stop.rolling and stop.roll_text == "先不搜：留 20 块，大约还输得起 2 次，多出来的再搜"
    assert roll(3, stop).roll_text == "先不搜：攒到 20 块，大约还输得起 2 次，多出来的再搜"
    assert not roll(24, stop).rolling and not roll(29, stop).rolling and roll(30, stop).rolling
    assert roll(24).rolling                                                                       # 新的一回合，没说过先不搜


def test_out_of_gold_is_still_rolling(at):
    """该全搜的时候钱花完了，不改口叫人攒钱：卖了牌、捡了钱再接着搜。"""
    dying = lambda gold: at("4-3", DRAVEN, 7, gold, 13, (8, 60), copies={"Draven": 5})  # noqa: E731
    for gold in (0, 1):
        assert dying(gold).rolling and dying(gold).roll == 0
        assert dying(gold).roll_text == "全搜，再输两次就出局，利息没用了：找 德莱文（5/9）。钱花完了，有了再接着搜"
    assert dying(3).rolling and dying(3).roll == 2


def test_waiting_for_the_next_round_is_not_taken_back(at):
    """说了钱留着下回合升，花掉一两块还是留着；已经在搜的，多了两块也接着搜。"""
    look = lambda gold, before=None: at("4-1", THRESH, 7, gold, 25, (24, 60), on="Nasus Braum", copies={"Braum": 2}, before=before)  # noqa: E731
    least = next(g for g in range(30, 60) if not look(g).rolling)
    wait, going = look(least), look(least - 2)
    assert going.rolling and not look(least - 2, wait).rolling and look(least + 1, going).rolling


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


def test_nothing_is_saved_for_the_grave(at, planner):  # noqa: F811
    """再输一次就出局：关键牌齐了也不叫人攒钱升 9，场上的、最后要上的没两星的都去搜；升得起、又有人可上的就升。"""
    keys = {k.unit.removeprefix("DA_").removesuffix("19"): k.need for k in planner.keys(planner.snap.comp(THRESH))}
    on = " ".join(keys) + " Nasus"
    dying = at("5-3", THRESH, 8, 41, 8, (12, 68), on=on, copies=keys | {"Nasus": 2})
    assert dying.level_text == "先不升 9：先在 8 级把 内瑟斯 凑到 2 星" and dying.units[0] == unit("Nasus")
    assert dying.all_in and dying.roll == 40 and dying.roll_text.startswith("全搜，再输一次就出局，利息没用了：找 内瑟斯（2/3）")
    up = at("5-3", THRESH, 8, 60, 8, (12, 68), better(2.0), on=on, copies=keys | {"Nasus": 2})
    assert up.up and up.level_text == "升 9 级（56 块）：快出局了，关键牌也齐了，多上一个人" and up.roll == 4
    healthy = at("5-5", THRESH, 8, 41, 60, (12, 68), on=on, copies=keys | {"Nasus": 2})
    assert not healthy.rolling and "攒到" in healthy.level_text
    calm = at("5-7", THRESH, 8, 41, 8, (12, 68), on=on, copies=keys)
    assert not calm.rolling and calm.level_text == "先不升：还差 15 块，快出局了，别再攒" and "这回合不掉血" in calm.roll_text


def test_reroll_with_two_star_keys_rolls_at_six(at):
    assert at("3-5", ASHE, 6, 62, 80, (6, 36), copies={"Ashe": 6}).roll == 12
