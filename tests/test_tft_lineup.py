"""场上怎么摆（dev/lineup.py）：换一两个人多开羁绊、后期的牌来了就上场、装备什么时候交给后期主 C。英雄和羁绊是照 S19 抄的一小份。"""

from __future__ import annotations

from collections import Counter
from types import SimpleNamespace

import pytest

from tft_helper.data.models import Comp, Trait, Unit, UnitBuild
from tft_helper.data.pairs import Around, Pairs, PairSet, Totals
from tft_helper.data.snapshot import Snapshot
from tft_helper.dev.lineup import FIXES, Lineup, heir_text, perk, swap_text
from tft_helper.dev.routes import Hand
from tft_helper.vod.board import BoardGuess, TraitTable
from tft_helper.vod.game import Round

TRAITS = {
    "迅击鼓手": ((2, 3, 4, 5), "你的队伍获得0/10%攻击速度。【迅击鼓手】每0/2秒还会再获得1层攻击速度。"),
    "爵士乐": ((2, 3, 4), "每拥有1个处于激活状态的羁绊，你的队伍就会获得额外生命值和伤害增幅。"),
    "法师": ((2, 4, 6), "你的队伍获得法术加成，【法师】获得更多。"),
    "主宰": ((2, 4, 6), "【主宰】获得伤害减免，且基于其已损失生命值而提升。"),
    "护卫": ((2, 4, 6), "你的队伍获得0/15护甲和魔法抗性。【护卫】获得更多。"),
    "海之歌": ((1,), "获得可放置的乐器，能够强化邻格的友军。"),
    "真实伤害": ((3, 5), "处于A面时，通过赢得玩家对战赚取【珠光贵气】。"),
    "花式射手": ((2, 3, 4), "【花式射手】的攻击和技能会弹射。"),
    "离子火花": ((3, 5, 7, 10), "【离子火花】成员获得生命值。"),
}
# 名字：费用、定位、攻击距离、羁绊
UNITS = {
    "芸阿娜": (1, "物理射手", 4, "离子火花 迅击鼓手"),
    "吉格斯": (1, "魔法术师", 4, "法师 迅击鼓手"),
    "韦鲁斯": (1, "物理术师", 4, "迅击鼓手"),
    "佐伊": (1, "魔法术师", 4, "法师 海之歌"),
    "塔里克": (1, "魔法坦克", 1, "海之歌 主宰"),
    "凯南": (1, "魔法坦克", 1, "真实伤害 护卫"),
    "奥拉夫": (1, "物理坦克", 1, "主宰"),
    "卢锡安": (2, "物理射手", 4, "爵士乐 花式射手"),
    "奇亚娜": (2, "物理刺客", 1, "真实伤害"),
    "艾克": (3, "魔法坦克", 1, "真实伤害 主宰"),
    "巴德": (3, "魔法射手", 4, "爵士乐 迅击鼓手"),
    "布隆": (3, "魔法坦克", 1, "主宰"),
    "德莱文": (3, "物理射手", 4, "花式射手"),
    "卡莎": (4, "物理射手", 4, "花式射手 离子火花"),
    "锤石": (4, "魔法坦克", 1, "护卫"),
}


@pytest.fixture
def snap() -> Snapshot:
    names = {name: f"T_{k}" for k, name in enumerate(TRAITS)}
    found = Snapshot("TFTSet19", "Set 19", "19.2b", "zh_cn", 0, 0)
    found.traits.update({names[n]: Trait(names[n], n, points, desc=said) for n, (points, said) in TRAITS.items()})
    found.units.update({n: Unit(n, n, cost, tuple(names[t] for t in traits.split()), role, range=reach, tank="坦克" in role)
                        for n, (cost, role, reach, traits) in UNITS.items()})
    return found


def route(*units: str, carry: str = "", tank: str = ""):
    """一条路：最后要这些人，主 C、主坦照推荐出装认（主坦带的都是肉装）。"""
    builds = tuple(UnitBuild(u, items, 100, 4.0, 0.0) for u, items in ((carry, ("剑",) * 3), (tank, ("甲",) * 3)) if u)
    return SimpleNamespace(comp=Comp("1", "路", "A", 4.3, None, None, 0.02, 100, units, builds=builds))


class Table:
    """编一份局面，问它场上怎么摆。"""

    def __init__(self, snap: Snapshot, needs: tuple[str, ...] = (), pairs: Pairs | None = None) -> None:
        self.planner = SimpleNamespace(snap=snap, generic={"甲": "tank"}, main=lambda comp: needs)
        self.lineup = Lineup(self.planner, TraitTable.from_snapshot(snap, quick=True), pairs)
        self.name = snap.short_name

    def now(self, board: str, bench: str = "", shop: str = "", *, level: int = 0, gold: int = 30, best: str = "", two: str = "", sealed: str = "", emblems=()):
        on = tuple(board.split())
        copies = Counter({u: 1 for u in (*on, *bench.split())}) + Counter({u: 2 for u in two.split()})
        last = Round("2-5", 0, 30, level=level or len(on), size=len(on))
        last.board = BoardGuess(on, {u: 1.0 for u in on}, tuple(emblems))
        last.fought = {u: 1 for u in best.split()}
        hand = Hand(copies=copies, on=frozenset(on), now=(2, 5), sealed=frozenset(sealed.split()))
        return SimpleNamespace(rounds=(last,), hand=hand, shop=tuple(shop.split()), gold=gold, level=level or len(on), last={})

    def look(self, *args, routes=(), **more):
        return self.lineup.look(self.now(*args, **more), routes)

    def said(self, *args, **more) -> str:
        swap = self.look(*args, **more).swap
        return swap_text(swap, self.name) if swap else ""


@pytest.fixture
def table(snap):
    return Table(snap)


def test_a_dearer_card_takes_the_place_of_a_one_star(table):
    """玩家举的例子：芸阿娜当临时主 C，来了巴德，换下 1 星的吉格斯，迅击鼓手照样开着，1 费变成 3 费。"""
    found = table.look("芸阿娜 吉格斯 塔里克 凯南", "巴德", best="芸阿娜 吉格斯")
    assert found.carry == "芸阿娜" and found.swap.into == ("巴德",) and found.swap.out == ("吉格斯",)
    assert swap_text(found.swap, table.name) == "巴德 换下 吉格斯：1 费换成 3 费，迅击鼓手 2 还在"
    assert set(found.units) == {"芸阿娜", "塔里克", "凯南", "巴德"}


def test_a_two_star_stays_unless_the_new_one_opens_more(table):
    """吉格斯已经 2 星，就先不换；巴德还能多开一个羁绊（场上有卢锡安，开爵士乐 2）时才上，而且换下的不是 2 星的。"""
    two = "吉格斯 塔里克 凯南"
    stay = table.look("芸阿娜 吉格斯 塔里克 凯南", "巴德", best="芸阿娜 吉格斯", two=two)
    assert stay.swap is None and stay.no == "巴德 先不上：换下 吉格斯，少一个 2 星，不划算"
    more = table.look("芸阿娜 吉格斯 塔里克 凯南 卢锡安 佐伊", "巴德", best="芸阿娜 吉格斯", two=two + " 卢锡安")
    assert more.swap.into == ("巴德",) and more.swap.out == ("佐伊",) and any("爵士乐 2" in x for x in more.swap.good)


def test_the_swap_is_for_the_ones_who_carry(table):
    """都是 1 费、都能多开一档，上主 C 吃得到的那个：芸阿娜是物理的，用不上法师的法术加成。"""
    assert table.said("芸阿娜 塔里克 凯南 吉格斯", "佐伊 韦鲁斯", level=5, best="芸阿娜", two="塔里克 凯南 吉格斯") == "还有空位，上 韦鲁斯：给芸阿娜多开 迅击鼓手 3"
    assert table.look("芸阿娜 塔里克 凯南 吉格斯", "佐伊", level=5, best="吉格斯", two="塔里克 凯南").swap.good == ("给吉格斯多开 法师 2",)


def test_an_empty_place_is_filled_first(table):
    assert table.said("芸阿娜 吉格斯 塔里克 凯南", "奥拉夫", level=5, best="芸阿娜") == "还有空位，上 奥拉夫：多开 主宰 2"


def test_there_is_always_a_reason(table):
    """什么羁绊都没多开的，也说得出为什么：补个人、已经 2 星、前排不够。"""
    assert table.said("芸阿娜 塔里克 凯南 奇亚娜", "德莱文", level=5, best="芸阿娜") == "还有空位，上 德莱文：先补一个人"
    assert table.said("芸阿娜 塔里克 凯南 奇亚娜", "德莱文", level=5, best="芸阿娜", two="德莱文") == "还有空位，上 德莱文：德莱文 已经 2 星"
    assert table.said("芸阿娜 塔里克 佐伊 德莱文 巴德", "凯南", best="芸阿娜") == "凯南 换下 佐伊：前排不够，补一个"


def test_cards_of_the_last_board_go_on_as_soon_as_they_come(table):
    """后期的牌早早来了好几张：不用再上打工的，照手里的牌现组一个。"""
    end = route("德莱文", "卡莎", "布隆", "锤石", carry="卡莎", tank="锤石")
    found = table.look("芸阿娜 吉格斯 塔里克 凯南 奥拉夫", "德莱文 布隆 卡莎", routes=(end,), best="芸阿娜 吉格斯", two="芸阿娜")
    assert {"德莱文", "布隆", "卡莎"} <= set(found.units) and len(found.units) == 5 and found.carry in found.units
    assert "首选最后也要上" in found.swap.good


def test_items_go_to_the_last_carry_when_it_is_no_worse(table):
    """临时主 C 身上带着装备，不换他。首选的主 C 来了、底子不比他差，才说把装备交过去。"""
    end = route("德莱文", "卡莎", "锤石", carry="卡莎", tank="锤石")
    early = table.look("芸阿娜 吉格斯 塔里克 凯南", "卡莎", routes=(end,), best="芸阿娜", two="芸阿娜 吉格斯 塔里克 凯南")
    assert not early.heirs and "芸阿娜" in early.units
    late = table.look("芸阿娜 吉格斯 塔里克 凯南", "卡莎", routes=(end,), best="芸阿娜", two="芸阿娜 吉格斯 塔里克 凯南 卡莎")
    assert late.heirs == (("芸阿娜", "卡莎"),) and late.carry == "卡莎" and "芸阿娜" not in late.units
    assert heir_text(late, table.name) == "芸阿娜 的装备交给 卡莎（卖掉 芸阿娜，装备就回到装备栏）"
    # 现在带装备的最后也要上：卖不得
    both = route("芸阿娜", "卡莎", "锤石", carry="卡莎", tank="锤石")
    assert not table.look("芸阿娜 吉格斯 塔里克 凯南", "卡莎", routes=(both,), best="芸阿娜", two="芸阿娜 吉格斯 塔里克 凯南 卡莎").heirs


def test_helpers_for_unlocking_stay(snap):
    """正在凑首选的解锁条件：条件里写到的人不叫换下。"""
    snap.units["锤石"] = Unit("锤石", "锤石", 4, snap.units["锤石"].traits, "魔法坦克", unlock="使用【塔里克】或【吉格斯】赢下 2 回合", range=1, tank=True)
    end = route("锤石", "巴德")
    for sealed, out in (("", ("塔里克",)), ("锤石", ("佐伊",))):
        found = Table(snap, ("锤石",)).look("芸阿娜 吉格斯 塔里克 凯南 佐伊", "巴德", routes=(end,), best="芸阿娜", two="佐伊" if not sealed else "", sealed=sealed)
        assert found.swap.out == out


def test_a_trait_that_pays_is_kept_but_not_sought(table):
    """给钱的羁绊帮不上打架：开着的不叫人拆，没开的不叫人去开。"""
    assert table.look("芸阿娜 凯南 奇亚娜 塔里克", "艾克 布隆", level=5, best="芸阿娜").swap.gain == table.look("芸阿娜 凯南 奇亚娜 塔里克", "布隆", level=5, best="芸阿娜").swap.gain
    found = table.look("芸阿娜 凯南 奇亚娜 艾克 吉格斯", "巴德 布隆", best="芸阿娜")
    assert not {"凯南", "奇亚娜", "艾克"} & set(found.swap.out)


def test_buying_must_be_worth_the_gold(table):
    """商店里的也能换上来，写着要买；买了利息会少、钱不够的不说。"""
    assert table.said("芸阿娜 吉格斯 塔里克 凯南", "", "巴德", best="芸阿娜 吉格斯", gold=38).startswith("巴德（买） 换下 吉格斯")
    assert table.look("芸阿娜 吉格斯 塔里克 凯南", "", "巴德", best="芸阿娜", gold=2).swap is None
    dear, cheap = (table.look("芸阿娜 吉格斯 塔里克 凯南", "", "巴德", best="芸阿娜", gold=g).swap.gain for g in (30, 38))
    assert dear < cheap


def test_who_goes_on_at_the_next_level(table):
    now = table.now("芸阿娜 吉格斯 塔里克 凯南", "奥拉夫 巴德", best="芸阿娜")
    assert table.lineup.more(now, ()).into == ("巴德",)
    assert table.lineup.more(table.now("芸阿娜 吉格斯 塔里克 凯南", "", "巴德"), ()) is None            # 只在商店里的，还不是手里的


def test_a_level_up_is_planned_with_its_place_and_its_price(table):
    """这回合该升级的，照升完以后多一个位置、少花掉的那几块钱摆。"""
    now = table.now("芸阿娜 吉格斯 塔里克 凯南", "奥拉夫", "巴德", best="芸阿娜", gold=12)
    before, after = table.lineup.look(now, ()), table.lineup.look(now, (), xp=4)
    assert not before.up and len(before.units) == 4 and after.up and len(after.units) == 5
    assert swap_text(after.swap, table.name, after.up).startswith("升完上 巴德（买）：")
    poor = table.lineup.look(now, (), xp=10)                                                    # 升完只剩 2 块，买不起巴德
    assert "巴德" not in poor.units and swap_text(poor.swap, table.name, poor.up).startswith("升完上 奥拉夫")


def test_nothing_is_said_before_the_board_is_known(table):
    now = table.now("芸阿娜 吉格斯")
    now.rounds[0].board = None
    assert table.lineup.look(now, ()) is None and table.lineup.more(now, ()) is None


def test_the_same_position_is_not_worked_out_twice(table):
    now = table.now("芸阿娜 吉格斯 塔里克 凯南", "巴德", best="芸阿娜")
    assert table.lineup.look(now, ()) is table.lineup.look(now, ())


def together(count: int = 20000, traits: dict | None = None, **places: float) -> Pairs:
    """编一份搭配数据，芸阿娜的：和谁一起上（开着哪档羁绊）时平均第几名。不管谁，平时都是第 5 名。"""
    traits = traits or {}
    totals = Totals((10**6, 5.0), {u: (10**5, 5.0) for u in UNITS}, {t: (10**5, 5.0) for t in traits})
    around = Around((10**5, 5.0), {u: (count, avg) for u, avg in places.items()}, {t: (count, avg) for t, avg in traits.items()})
    return Pairs(early=PairSet("编的", totals=totals, units={"芸阿娜": around}))


def test_who_goes_well_with_the_carry_breaks_a_tie(snap):
    """上韦鲁斯给芸阿娜多开一档，上奥拉夫给塔里克多开一档，都是一费：这时看谁和临时主 C 合得来。局数太少的不当真。"""
    where = "芸阿娜 吉格斯 塔里克 凯南", "韦鲁斯 奥拉夫"
    likes = lambda pairs: Table(snap, pairs=pairs).look(*where, level=5, best="芸阿娜 塔里克", two="塔里克 凯南 吉格斯").swap  # noqa: E731
    one, other = likes(together(韦鲁斯=4.4, 奥拉夫=5.5)), likes(together(韦鲁斯=5.5, 奥拉夫=4.4))
    assert one.into == ("韦鲁斯",) and "韦鲁斯 和芸阿娜搭得好" in one.good and other.into == ("奥拉夫",) and "奥拉夫 和芸阿娜搭得好" in other.good
    assert not any("搭" in x for swap in (likes(None), likes(together(120, 韦鲁斯=4.4, 奥拉夫=5.5))) for x in (*swap.good, *swap.bad))
    # 开着哪档羁绊时他打得好，也算
    drums = snap.units["韦鲁斯"].traits[0]
    assert likes(together(traits={(drums, 2): 5.6, (drums, 1): 4.4})).into == ("奥拉夫",)


def test_a_good_match_does_not_outweigh_a_star(snap):
    """搭配只是小分：2 星的吉格斯还是不换 1 星的巴德。"""
    fond = Table(snap, pairs=together(巴德=4.0, 吉格斯=5.2))
    assert fond.look("芸阿娜 吉格斯 塔里克 凯南", "巴德", best="芸阿娜 吉格斯", two="吉格斯 塔里克 凯南").swap is None
    assert fond.said("芸阿娜 吉格斯 塔里克 凯南", "巴德", best="芸阿娜 吉格斯") == "巴德 换下 吉格斯：1 费换成 3 费，迅击鼓手 2 还在，巴德 和芸阿娜搭得好"


def test_what_a_trait_is_good_for(snap):
    """照说明里的字认帮输出还是帮前排；认不准的写死。"""
    perks = {t.name: perk(t) for t in snap.traits.values()}
    assert perks["真实伤害"].money and not perks["法师"].tough and perks["法师"].kind == "魔法" and perks["法师"].team
    assert perks["护卫"].tough and not perks["护卫"].damage and perks["爵士乐"].damage and perks["爵士乐"].tough
    assert all(perk(Trait(i, "", desc="金币")) == fixed for i, fixed in FIXES.items())
