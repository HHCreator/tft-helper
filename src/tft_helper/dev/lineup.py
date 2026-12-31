"""场上怎么摆（开发者功能）：手里的牌怎么挑几个上场现在最能打，先换哪一两个，再来谁最好。

来牌是随机的，不能只等着某个阵容要的那几张。所以不套哪一套：手里的牌所有挑法都算一遍分（boards.py），挑最高的。
过渡也不是一直上那几个打工的人，要看着场上的临时主 C、主坦：来了更贵的牌，或者换一个人能给主 C 多开一个输出羁绊、
给主坦多开一个肉羁绊，就换。换不换要取舍，几样东西都折成分来比：

- 星级、费用：每升一星 star 分，每贵一费 cost 分，又贵又升了星的另外加（both）；
- 羁绊：开到要几个人的那一档，就照几个人算分，每两个人主 C、主坦吃得到的算 helps 分，吃不到的算 idle 分；一个人就开的那一档只算 alone 分，
  谁上谁有。最后也要开到这一档的，再照机会加一点（lasts）。给钱的羁绊帮不上打架，不叫人去开；已经开着的攒到一半，也不叫人拆；
- 搭配：两两之间搭得好的加分，不搭的扣分（bonds.py）。每个人和别人平均每好一名算 bond 分，没有数据就不算；
- 最后用得上他的加分，用得上的机会有多大（每条路走成的机会乘起来）就加 ending 分的几成：早晚要上，来了就不用再上打工的了；
- 前排、后排太少的，每少一个扣 short 分。要几个照一共有几个位置算，空着的位置不算：有空位、手里又有人可上，再弱也比空着强。

分两段算：过渡的时候（EARLY），两星打工的很能打；四阶段起（LATE）照最后的阵容摆，羁绊凑不凑得齐、最后要的人上没上，比多一颗星要紧。

所以 1 星的一费换成三费，羁绊不少就该换；2 星的一费换成 1 星的三费不划算，除非还能多开羁绊。
说过换谁，好得差不多就还是他（STICK），不为多零点几分改口；要换下的人升了星，才重新比。要换好几个的，先说马上好得最多的一两个，一下子全换照做不过来。
只摆手里有的：商店里的牌也算进来的话，搜一次牌就换一套说法，没法照着做。商店里来了能变强的，tips.py 单独说买。

还算两样：再来哪一张，这一套能强多少（多开一档羁绊、升一颗星）；其中强得多、这一级又见得到的，写成“最该找”。备战席上的，
最后多半用得上的、差一张就升星的、等那几张来了就能上的留着，别的缺钱时可以卖。

临时主 C、主坦身上带着装备，平时不换他们；首选少不了的那几个（名字里的、主 C、主坦）上了场，也不换下。首选的主 C、主坦来了，而且不比他们差，才说把装备交过去：
主 C、主坦的星级和费用算双份（装备是照他们的底子放大的），交过去更好才说。正在凑首选的解锁条件的人也不拆。

分量是照高手手里有这些牌的时候真的怎么摆定的，换赛季不用改；哪种羁绊帮谁照说明里的字认，没有说明的和光看字会认错的写在 FIXES，换赛季要看一遍。

不联网、不碰界面。
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, replace
from functools import cached_property
from itertools import combinations
from typing import Callable, Collection, Iterable, Iterator, Mapping, Sequence

import numpy as np

from tft_helper import itemplan
from tft_helper.data.models import Comp, Trait, Unit
from tft_helper.data.pairs import Pairs
from tft_helper.dev.boards import CROWD, MOST, Sheet
from tft_helper.dev.bonds import Bonds
from tft_helper.dev.follow import held
from tft_helper.dev.routes import POOL, SHOP, Planner, Route, slot_chance
from tft_helper.vod.board import TraitTable
from tft_helper.vod.game import Round, star_guess
from tft_helper.vod.now import Now
from tft_helper.vod.unlock import wanted

PAYING = 100.0                # 给钱的羁绊已经开着，少一档扣这么多：等于不许
BODY = 1.0                    # 多上一个人，光是人就值这么多
FRONT, BACK = 0.4, 0.3        # 场上至少这么大比例是前排、是后排
EFFORT = 0.6                  # 换两个以上的，每多一个要多出这么多分：分数差不多就少换几个
LEAST = 0.5                   # 多出这么多分才说
STICK, STILL = 0.9, 0.3       # 刚才说的换法，比现在最好的差不到这么多分、换了还能多出这么多分，就还是它
SAME = 0.7                    # 刚才说的临时主坦，底子差不到这么多分（贵一费）就还是他
FEWER = 3.0                   # 秒：场上的人几星是照买过几张估的，估少了多半过一两秒又估回来，要这么久都是少的才算
MOST_OUT, MOST_FREE = 2, 2    # 一次最多说换几个、最多补几个空位
STEP = 0.05                   # 机会按这么细算：差一点点不用从头再比一遍
FINDS, FOUND = 3, 1.5         # 最该找的最多说几张，来了至少要强这么多分
WORTH = 1.0                   # 商店里正好有的，买了强这么多分就说
TOLD, STAYS = 1.3, 0.7        # 这回合说过该找的，排先后时算强这么多倍，门槛只要这么多成：别的差不多就还是他
SHOPS = 5                     # 接下来大约看几批商店：见不到的，再强也不排在前面
KEEP, PAIR = 0.3, 0.1         # 最后用得上的机会有这么大就留着；差一张就升星的、四阶段起再多一个位置就上的，有这么大就留着
SHEETS = 40                   # 最多记着几张算过的表
FIGHTS = 3                    # 临时主 C 看最近几次打的伤害
DEAR = 3                      # 这么贵的牌不值得换上去时，说一句为什么

# 说明里写着这些字，就是帮输出的、帮前排的、给钱的
DAMAGE = re.compile("攻击速度|物理加成|法术加成|伤害增幅|暴击|法力|弹射|再额外发射|属性|强化|聚光灯")
TOUGH = re.compile("生命值|护甲|魔法抗性|护盾|伤害减免|治疗|属性|强化")
MONEY = re.compile("金币|珠光贵气")
TEAM = re.compile("你的队伍|你的小队|友军")
PHYSICAL, MAGIC = re.compile("物理加成"), re.compile("法术加成")
ANYONE = re.compile("攻击速度|伤害增幅|暴击|法力|弹射|再额外发射|属性|强化|聚光灯")


@dataclass(frozen=True)
class Weights:
    """各样东西几分。1 分大约是“手里有的话，高手摆上它的几率多七成”。"""

    star: float                          # 升一星
    cost: float                          # 贵一费
    both: float                          # 又贵又升了星，另外再加：贵几费乘升几星
    helps: float                         # 羁绊开到几个人的那一档，每两个人：主 C、主坦吃得到的
    idle: float                          # 他们吃不到的
    alone: float                         # 一个人就能开的那一档
    lasts: tuple[float, float]           # 最后也要开到的，每一档另外再加：(吃得到的, 吃不到的)
    ending: float                        # 最后一定要他
    bond: float                          # 搭配，每个人和别人平均每好一名
    short: float                         # 前排（后排）每少一个，扣几分


EARLY = Weights(star=1.7, cost=0.4, both=1.25, helps=3.2, idle=2.2, alone=1.4, lasts=(0.0, 2.0), ending=2.0, bond=0.6, short=1.8)
LATE = Weights(star=0.8, cost=0.65, both=0.45, helps=2.5, idle=2.3, alone=0.25, lasts=(0.4, 0.0), ending=2.2, bond=1.4, short=3.0)
LATE_FROM = (4, 1)                                      # 从这回合起照后一套算

Leads = tuple[str, str]                                 # (主 C, 主坦)，没有是空
Ways = tuple[tuple[str, ...], tuple[str, ...]]          # (换下谁, 上谁)
Heirs = tuple[tuple[str, str], ...]                     # ((现在带着装备的, 该换成谁带), ……)
Likely = Sequence[tuple[Comp, float]]                   # [(阵容, 最后走成它的机会)]


@dataclass(frozen=True)
class Perk:
    """一种羁绊帮谁。"""

    damage: bool = True
    tough: bool = False
    team: bool = False                   # 全队都有，不然只有自己人有
    money: bool = False                  # 给钱、攒奖励的，帮不上打架
    kind: str = ""                       # 只帮物理的（“物理”）、只帮魔法的（“魔法”）；谁都帮是空
    gives: float = 0.0                   # 开着打一架还送东西，每一档另外值几分

    def helps(self, trait: str, who: Unit | None) -> bool:
        """他吃不吃得到，用不用得上。"""
        if who is None or self.money or not (self.team or trait in who.traits):
            return False
        return self.tough if who.tank else self.damage and (not self.kind or self.kind == who.role[:2] or who.role.startswith("混伤"))


# MetaTFT 没给说明的，和光看说明里的字会认错的（S19，照 Mobalytics 的赛季介绍核对的）
FIXES: dict[str, Perk] = {
    "DA_DemonVision19": Perk(damage=False, tough=True, team=True),      # 摇滚恶魔：召唤一个站前排的大家伙
    "DA_Heartsteel19": Perk(tough=True, team=True),                     # 心之钢：全队的攻速、全能吸血这些
    "DA_Pentakill19": Perk(),                                           # 五杀乐队：说明里的“生命值”说的是敌人
    "DA_Mosher19": Perk(),                                              # 舞者：说明里的“生命值”是血越少越强，不加血
    "DA_Collab19": Perk(gives=1.0),                                     # 合奏：打着打着送合奏棋子。只有知道这一局是哪几个（collab.py）才算
}


def perk(trait: Trait) -> Perk:
    if trait.id in FIXES:
        return FIXES[trait.id]
    said = trait.desc
    if MONEY.search(said):
        return Perk(damage=False, money=True)
    damage, tough = bool(DAMAGE.search(said)), bool(TOUGH.search(said))
    physical, magic = bool(PHYSICAL.search(said)), bool(MAGIC.search(said))
    kind = "" if physical == magic or ANYONE.search(said) else "物理" if physical else "魔法"
    return Perk(damage or not tough, tough, bool(TEAM.search(said)), kind=kind)


@dataclass(frozen=True)
class Swap:
    """上谁、换下谁，好在哪、代价是什么。"""

    into: tuple[str, ...]
    out: tuple[str, ...]
    gain: float
    good: tuple[str, ...] = ()
    bad: tuple[str, ...] = ()


@dataclass(frozen=True)
class Find:
    """再来一张谁，现在的这一套就能更强。"""

    unit: str
    star: int                            # 来了他就是几星
    gain: float                          # 强几分
    chance: float                        # 每批商店里见到他的机会
    why: str                             # 强在哪
    team: tuple[str, ...]                # 来了以后上哪几个


@dataclass(frozen=True)
class Stand:
    """场上现在怎么样，怎么摆更好。"""

    carry: str                           # 临时主 C、主坦：没有是空
    tank: str
    units: tuple[str, ...]               # 手里的牌现在最能打的一套：没什么可换的就是场上这几个
    swap: Swap | None = None             # 先换哪几个。差得多的时候，换完这几个还没到 units
    no: str = ""                         # 手里有张贵的，可是不值得换：为什么
    heirs: Heirs = ()                    # 装备该交给谁
    up: bool = False                     # 照升一级以后的位置和钱算的
    later: tuple[str, ...] = ()          # swap 换完，接着还要上谁
    tiers: tuple[tuple[str, int], ...] = ()                       # 这一套开着的羁绊 → 第几档，主 C、主坦吃得到的在前
    finds: tuple[Find, ...] = ()         # 最该找的几张
    better: tuple[Find, ...] = ()        # 来了就能变强的都在这里：商店里正好有，就说买
    keep: tuple[str, ...] = ()           # 备战席上值得留的
    spare: tuple[str, ...] = ()          # 备战席上多半用不上的，缺钱可以卖

    @property
    def sold(self) -> frozenset[str]:
        """要卖掉、把装备交出去的。"""
        return frozenset(old for old, _ in self.heirs)

    def hold(self, units: Collection[str]) -> Stand:
        """备战席上的这几个别的地方还要用：留着，别说用不上。"""
        more = tuple(u for u in self.spare if u in units)
        return replace(self, keep=(*self.keep, *more), spare=tuple(u for u in self.spare if u not in more)) if more else self


@dataclass(frozen=True)
class Opening:
    """要开某个羁绊的话，手里的牌怎么摆。"""

    units: tuple[str, ...]
    swap: Swap | None                    # 上谁、换下谁；场上已经开着是 None
    loss: float                          # 比最能打的那一套弱几分，它带来的好处也算进去了


@dataclass(frozen=True)
class _Case:
    """一份局面：谁在场上、还能上谁、各几星。局面没变就不用再算。"""

    board: tuple[str, ...]
    spare: tuple[str, ...]               # 备战席上的，值得试的在前
    stars: tuple[tuple[str, int], ...]
    emblems: tuple[str, ...]
    free: int                            # 还空着几个位置
    leads: Leads                         # 临时主 C、主坦
    fixed: frozenset[str]                # 不能换下去的
    pick: frozenset[str]                 # 首选最后要谁
    future: tuple[tuple[str, float], ...]                         # 最后用得上他的机会
    ends: tuple[tuple[str, tuple[tuple[int, float], ...]], ...]   # 羁绊 → 最后开到第几档，各有多大机会
    paying: tuple[tuple[str, int], ...]  # 开着的给钱的羁绊 → 第几档
    heirs: Heirs = ()                    # 首选的主 C、主坦已经在手里，可以接过装备
    up: bool = False                     # 照升一级以后算的
    points: Weights = EARLY
    coming: tuple[tuple[str, int, float], ...] = ()               # 再来一张就不一样的：(谁, 那时几星, 每批商店里见到他的机会)
    pairs: frozenset[str] = frozenset()  # 差一张就升星的
    new: frozenset[str] = frozenset()    # 备战席上刚买进来几秒的

    @cached_property
    def star(self) -> dict[str, int]:
        return dict(self.stars)

    @cached_property
    def later(self) -> dict[str, float]:
        return dict(self.future)

    @property
    def leaving(self) -> list[str]:
        return [u for u in self.board if u not in self.fixed]


@dataclass(frozen=True)
class _Plan:
    """一套摆法：比现在好几分。"""

    gain: float
    units: tuple[str, ...]
    leads: Leads
    heirs: Heirs = ()


class Lineup:
    """照一份数据算场上怎么摆。pairs 是搭配数据，没有也能算。"""

    def __init__(self, planner: Planner, table: TraitTable, pairs: Pairs | None = None) -> None:
        self.bonds, self.starred = Bonds(pairs), table.starred
        self.use(planner)
        self.forget()

    def use(self, planner: Planner) -> None:
        """照这份数据算。同一局里知道了哪几个英雄多一个羁绊，换一份就行：刚才说的还算数。"""
        self.planner, self.snap = planner, planner.snap
        self.perks = {t.id: perk(t) for t in self.snap.traits.values() if not t.unique}
        self._order = tuple(self.perks)          # 表里第几列是哪个羁绊
        self._traits = {u.id: tuple(t for t in u.traits if t in self.perks) for u in self.snap.units.values()}
        self._known = None
        self._sheets: dict[tuple, Sheet] = {}

    def forget(self) -> None:
        """新的一局：刚才说的都不算了。"""
        self._known: tuple[_Case, Stand] | None = None
        self._ways: dict[tuple[str, int], Opening | None] = {}
        self._leads: Leads = "", ""
        self._stars: dict[str, tuple[int, float]] = {}                                   # 场上的人 → (几星, 最近一次这么估是第几秒)
        self._told: tuple[frozenset[str], Heirs, dict[str, int]] = frozenset(), (), {}   # 刚才说的摆法：(场上是谁, 装备交给谁, 换下的几星)
        self._turn: tuple[int, int] = (0, 0)                                              # 哪回合
        self._sought: frozenset[str] = frozenset()                                       # 这回合说过最该找谁、备战席上留谁
        self._kept: frozenset[str] = frozenset()

    def look(self, now: Now, routes: Sequence[Route], up: bool = False, likely: Likely = ()) -> Stand | None:
        """场上是谁还不知道时是 None。up：这回合该升级的，照多一个位置以后算。likely：最后走成每条路的机会，没给就只照首选。"""
        case = self._case(now, routes, up, likely)
        if case is None:
            return None
        if now.hand.now != self._turn:
            self._turn, self._sought, self._kept, self._known = now.hand.now, frozenset(), frozenset(), None
        self._leads = case.leads
        if self._known is None or self._known[0] != case:
            self._known, self._ways = (case, self._best(case)), {}
        return self._known[1]

    def more(self, now: Now, routes: Sequence[Route], likely: Likely = ()) -> Swap | None:
        """升一级、多一个位置，手里的上谁最好。没人可上是 None。"""
        case = self._case(now, routes, False, likely)
        if case is None or not case.spare:
            return None
        case = replace(case, free=case.free + 1)
        gains = self._gains(case, self._sheet(case, case.leads), [(*case.board, u) for u in case.spare])
        gain, unit = max(zip(gains.tolist(), case.spare))
        return self._swap(case, (), (unit,), gain, case.leads)

    def opening(self, trait: str, people: int) -> Opening | None:
        """刚才看的那份局面（look），要让 trait 有 people 个人的话怎么摆最能打。手里凑不出来是 None。先不动首选的主要英雄，不行就只留主 C、主坦，再不行只留主 C。"""
        if self._known is None or trait not in self.perks:
            return None
        if (trait, people) not in self._ways:
            self._ways[trait, people] = self._opening(*self._known, self._order.index(trait), people)
        return self._ways[trait, people]

    def _opening(self, case: _Case, stand: Stand, trait: int, people: int) -> Opening | None:
        leads, off, new = self._passed(case, stand.heirs)
        sheet, best = self._sheet(case, leads), 0.0
        size = min(len(case.board) + case.free, len(case.board) + len(case.spare) - len(off))
        for must in dict.fromkeys((self._staying(case, off, new), *(tuple(filter(None, leads[:n])) for n in (2, 1)))):
            boards = sheet.every(size, must, off)
            gains, there = self._gains(case, sheet, boards), sheet.people(boards, trait) >= people
            best = max(best, gains.max(initial=0.0))
            if there.any():
                k = int(np.where(there, gains, -math.inf).argmax())
                units, gain = sheet.names(boards[k]), float(gains[k])
                into, out = (tuple(u for u in side if u not in other) for side, other in ((units, case.board), (case.board, units)))
                return Opening(units, self._swap(case, out, into, gain, leads) if into else None, round(best - gain, 2))
        return None

    # ---- 局面 ----

    def _case(self, now: Now, routes: Sequence[Route], up: bool = False, likely: Likely = ()) -> _Case | None:
        units, copies = self.snap.units, now.hand.copies or {}
        last = next((r for r in reversed(now.rounds) if r.board), None)
        board = tuple(u for u in (last.board.units if last else ()) if u in units)
        if last is None or not board:
            return None
        stars = {u: self._steady(u, max(star_guess(copies.get(u, 1)), last.stars.get(u, 1)), now.t) for u in board}
        spare = {u: star_guess(copies.get(u, 1)) for u in sorted(held(now.hand)) if u not in board and u in units and units[u].traits}
        pick, points = routes[0].comp if routes else None, LATE if now.hand.now >= LATE_FROM else EARLY
        leads = self.leads(now.rounds, board, stars, points)
        core = {*self.planner.main(pick), *itemplan.main_units(self.snap, pick, self.planner.generic)} if pick else set()
        helping = {u for goal in (self.planner.main(pick) if pick else ()) if goal in now.hand.sealed for u in wanted(units[goal], board, self.snap)}     # 正在凑条件的，别拆
        fixed = {u for u in (*leads, *core, *helping) if u in board} | set(last.board.doubtful()) & set(board)      # 在不在场上都没把握的，也别叫人换下
        level = (now.level or 0) + up
        free = min(MOST_FREE, max(0, level - max(last.size or 0, len(board))))
        everyone, emblems = {**spare, **stars}, tuple(last.board.emblems)
        paying = tuple(sorted((t, tier) for t, tier in self.tiers(board, stars, emblems).items() if self.perks[t].money))
        case = _Case(board, tuple(spare), tuple(sorted(everyone.items())), emblems, free, leads, frozenset(fixed),
                     frozenset(pick.units) if pick else frozenset(), *self._ahead(likely or ([(pick, 1.0)] if pick else ()), everyone),
                     paying, self._heirs(pick, leads, everyone, points, helping), up, points)
        coming = tuple(self._coming(now, level, stars))
        return replace(case, spare=self._worth_trying(case), coming=coming, pairs=frozenset(u for u, star, _ in coming if star > 1), new=now.new.intersection(spare))

    def _coming(self, now: Now, level: int, stars: Mapping[str, int]) -> Iterator[tuple[str, int, float]]:
        """这一级的商店里见得到、再来一张就不一样的：手里没有的，差一张就升星的。还没解锁的见不到。"""
        copies, odds = now.hand.copies or {}, SHOP.get(level, {})
        for u, info in self.snap.units.items():
            have = copies.get(u, int(u in stars))
            if u not in self.snap.unit_stats or not info.traits or not odds.get(info.cost) or u in now.hand.sealed or info.unlockable and u not in now.unlocked:
                continue
            if star_guess(have + 1) > (max(star_guess(have), stars.get(u, 1)) if have else 0):
                slot = slot_chance(level, info.cost, POOL[info.cost] - have - self.planner.usual[u], self.planner.others(u))
                yield u, star_guess(have + 1), round(1 - (1 - slot) ** 5, 2)

    def _steady(self, unit: str, star: int, t: float) -> int:
        """几星：多了马上算，少了等一等。"""
        had, at = self._stars.get(unit, (0, t))
        if star >= had or t >= at + FEWER:
            self._stars[unit] = had, at = star, t
        return had

    def _ahead(self, likely: Likely, units: Iterable[str]) -> tuple[tuple[tuple[str, float], ...], tuple[tuple[str, tuple[tuple[int, float], ...]], ...]]:
        """最后用得上每个人的机会，和每个羁绊最后开到第几档。机会凑成整的：差一点点不用从头再算。"""
        later, ends = Counter(), {}
        for comp, chance in likely:
            for u in comp.units:
                later[u] += chance
            for t in comp.traits:
                ends.setdefault(t.id, Counter())[t.level] += chance
        near = lambda x: round(round(x / STEP) * STEP, 2)  # noqa: E731
        return (tuple(sorted((u, near(later[u])) for u in units if near(later[u]))),
                tuple(sorted((t, tuple(sorted((tier, near(x)) for tier, x in tiers.items() if near(x)))) for t, tiers in ends.items() if t in self.perks)))

    def _worth_trying(self, case: _Case) -> tuple[str, ...]:
        """备战席、商店里的，单独换上去最值得的在前。加起来超过 MOST 套的不试了。"""
        if not case.spare:
            return ()
        sheet, alone = self._sheet(case, case.leads), {}
        for u in case.spare:
            swaps = [*([(*case.board, u)] if case.free else []), *((*(x for x in case.board if x != out), u) for out in case.leaving)]
            alone[u] = float(self._gains(case, sheet, swaps).max()) if swaps else -math.inf
        found = sorted(case.spare, key=lambda u: (-alone[u], u))
        places = len(case.leaving) + case.free
        while found and math.comb(len(case.leaving) + len(found), places) > MOST:
            found.pop()
        return tuple(found)

    def _worth(self, unit: str, stars: Mapping[str, int], points: Weights, lead: bool = False) -> float:
        """这个人的底子：费用和星级。lead：主 C、主坦身上带着装备，算双份。"""
        dear, high = self.snap.units[unit].cost - 1, stars.get(unit, 1) - 1
        return (points.cost * dear + points.star * high) * (1 + lead) + points.both * dear * high

    def leads(self, rounds: Sequence[Round], board: Sequence[str], stars: Mapping[str, int], points: Weights) -> Leads:
        """(临时主 C, 临时主坦)。主 C 是最近几次打的时候，伤害平均排得最前的输出；主坦是最硬的坦克。差不多的，还是刚才说的那个。"""
        fights = [list(r.fought) for r in rounds if r.fought][-FIGHTS:]

        def rank(unit: str) -> float:
            seen = [f.index(unit) for f in fights if unit in f]
            return sum(seen) / len(seen) if seen else math.inf

        carries = [u for u in board if not self.snap.units[u].tank]
        tanks = [u for u in board if self.snap.units[u].tank]
        worth = lambda u: self._worth(u, stars, points) + SAME * (u in self._leads)  # noqa: E731
        return (min(carries, key=lambda u: (rank(u), -worth(u), u), default=""),
                min(tanks, key=lambda u: (-worth(u), rank(u), u), default=""))

    def _heirs(self, pick, leads: Leads, stars: Mapping[str, int], points: Weights, helping: Collection[str]) -> Heirs:
        """首选的主 C、主坦已经在手里，而且不比现在带装备的差：装备可以交给他。装备不是一路的不算；现在带着的最后也要上的、正在凑解锁条件的，卖不得。"""
        units, out = self.snap.units, []
        for old, new in zip(leads, itemplan.main_units(self.snap, pick, self.planner.generic) if pick else ()):
            if old and new in stars and new != old and old not in pick.units and old not in helping and units[old].tank == units[new].tank:
                if (units[old].tank or units[old].role[:2] == units[new].role[:2]) and self._worth(new, stars, points) >= self._worth(old, stars, points):
                    out.append((old, new))
        return tuple(out)

    # ---- 比 ----

    def _best(self, case: _Case) -> Stand:
        """手里的牌怎么摆最能打，先换哪几个。"""
        best = max((self._plan(case, chosen) for n in range(len(case.heirs) + 1) for chosen in combinations(case.heirs, n)), key=lambda x: x.gain)
        again, room = self._again(case), min(case.free, len(case.spare))             # room：有空位，手里又有人可上
        if again and again.gain >= best.gain - STICK and (room or again.gain >= STILL):
            best = again
        elif best.gain < LEAST and not room:
            best = _Plan(0.0, case.board, case.leads)
        self._told = frozenset(best.units), best.heirs, {u: case.star[u] for u in case.board if u not in best.units}
        out, into = self._first(case, best)
        units = tuple(sorted(best.units, key=lambda u: (u not in case.board, case.board.index(u) if u in case.board else 0)))
        swap = self._swap(case, out, into, self._gain(case, best.leads, out, into), best.leads) if out or into else None
        tiers = self.tiers(units, case.star, case.emblems)
        shown = tuple(sorted(tiers.items(), key=lambda x: (not self.eaters(best.leads, x[0]), -x[1], x[0])))
        best = replace(best, units=units)
        better = self._better(case, best)
        finds = self._finds(better)
        return Stand(*best.leads, units, swap, self._why_not(case, best.units), best.heirs, case.up, tuple(u for u in units if u not in case.board and u not in into),
                     shown, finds, better, *self._bench(case, best, finds, better))

    def _plan(self, case: _Case, heirs: Heirs) -> _Plan:
        """装备照 heirs 交好以后，哪一套最好：所有挑法都比。"""
        _, off, new = self._passed(case, heirs)
        return self._fill(case, heirs, self._staying(case, off, new))

    def _staying(self, case: _Case, off: Collection[str], new: Iterable[str]) -> tuple[str, ...]:
        """一定在场上的：不能换下去的，和接过装备的。"""
        return tuple(dict.fromkeys((*(u for u in case.board if u in case.fixed and u not in off), *new)))

    def _fill(self, case: _Case, heirs: Heirs, must: Iterable[str]) -> _Plan:
        """must 一定在场上，别的位置都上满，怎么摆最好。"""
        leads, off, _ = self._passed(case, heirs)
        sheet, there = self._sheet(case, leads), len(case.board)
        boards = sheet.every(min(there + case.free, there + len(case.spare) - len(off)), tuple(must), off)
        if not len(boards):
            return _Plan(-math.inf, case.board, case.leads)
        gains = self._gains(case, sheet, boards)
        k = int(gains.argmax())
        return _Plan(float(gains[k]), sheet.names(boards[k]), leads, heirs)

    def _better(self, case: _Case, plan: _Plan) -> tuple[Find, ...]:
        """来了以后手里的牌重新摆，比现在强的，强得多的在前。四阶段起首选用不上的新人不算：钱要留着找首选的人。"""
        coming = {u: (star, chance) for u, star, chance in case.coming if star > 1 or case.points is EARLY or u in case.pick}
        mine = (*case.board, *case.spare)
        fresh = [u for u in coming if u not in mine]
        if not coming:
            return ()
        after = replace(case, spare=tuple(u for u in (*mine, *fresh) if u not in case.board), stars=(*case.stars, *((u, 1) for u in fresh if u not in case.star)))
        sheet, must, gone = self._draw(after, plan.leads), tuple(u for u in plan.units if u in case.fixed or u in plan.leads), [old for old, _ in plan.heirs]
        now = float(sheet.score(sheet.rows(plan.units))[0])
        fits, free = [u for u in mine if u not in gone], len(case.board) + case.free > len(plan.units)
        rest = sheet.every(len(plan.units) - (not free), must, [*gone, *fresh])
        out = []
        tried = [u for u in coming if u in fresh or u in fits and u not in plan.units]
        best = sheet.joined(rest, tried) if len(rest) and tried else np.zeros((0, 0))
        for u, (star, chance) in coming.items():
            if u in plan.units:
                gain, team = self._rise(u, star, case, plan.leads), plan.units
            elif u in tried and len(best):
                column = best[:, tried.index(u)]
                k = int(column.argmax())
                gain, team = float(column[k]) - now + (self._rise(u, star, case, plan.leads) if u in fits else 0.0), (*sheet.names(rest[k]), u)
            else:
                continue
            if gain >= (EFFORT if u in case.board and u not in plan.units else WORTH):          # 正要换下的人，升了星就不用换：多出一点就说
                out.append(Find(u, star, round(gain, 2), chance, self._why_find(replace(after, board=plan.units), u, star, team, plan.leads), team))
        return tuple(sorted(out, key=lambda x: (-x.gain, x.unit)))

    def _finds(self, better: Sequence[Find]) -> tuple[Find, ...]:
        """最该找的几张：强得多，这几批商店里又见得到的。"""
        first = lambda x: -x.gain * (1 - (1 - x.chance) ** SHOPS) * (TOLD if x.unit in self._sought else 1)  # noqa: E731
        found = [x for x in better if x.gain >= FOUND * (STAYS if x.unit in self._sought else 1)]
        out = tuple(sorted(found, key=lambda x: (first(x), x.unit))[:FINDS])
        self._sought |= {x.unit for x in out}
        return out

    def _rise(self, unit: str, star: int, case: _Case, leads: Leads) -> float:
        """再升到 star 星，多几分。"""
        return self._worth(unit, {unit: star}, case.points, unit in leads) - self._worth(unit, case.star, case.points, unit in leads)

    def _why_find(self, case: _Case, unit: str, star: int, team: Sequence[str], leads: Leads) -> str:
        if star > 1:
            return f"再来 1 张就 {star} 星"
        good, _ = self._reasons(case, [u for u in case.board if u not in team], [u for u in team if u not in case.board], leads)
        return good[0] if good else ""

    def _bench(self, case: _Case, plan: _Plan, finds: Sequence[Find], better: Sequence[Find]) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """备战席上的：(值得留的, 用不上的)。首选最后要的、升了星就强不少的都留；升一级、多一个位置就上得了的，过渡的时候都留，
        四阶段起多半等不到那时候，最后也有点机会用得上的才留。说过先别卖的，这一回合里不改口；刚买进来几秒的先不说，搜牌的时候买了马上又卖掉的很多。"""
        bench, later = [u for u, _ in case.stars if u not in (*plan.units, *case.board, *case.new)], case.later
        if not bench:
            return (), ()
        wider = set(self._plan(replace(case, free=case.free + 1), plan.heirs).units)
        soon = {u for x in finds for u in x.team} | {x.unit for x in better if x.star > 1} | case.fixed | case.pick | self._kept | (wider if case.points is EARLY else set())
        keep = {u for u in bench if u in soon or later.get(u, 0.0) >= (PAIR if u in case.pairs | wider else KEEP)}
        self._kept |= keep
        order = lambda u: (-later.get(u, 0.0), -self.snap.unit_cost(u), u)  # noqa: E731
        return tuple(sorted(keep, key=order)), tuple(sorted(set(bench) - keep, key=order))

    def _passed(self, case: _Case, heirs: Heirs) -> tuple[Leads, list[str], list[str]]:
        """装备交好以后的 (主 C 主坦, 卖掉谁, 谁接过来)：卖掉原来带着的，装备才拿得回来。"""
        given = dict(heirs)
        return tuple(given.get(u, u) for u in case.leads), [old for old, _ in heirs], [new for _, new in heirs]

    def _again(self, case: _Case) -> _Plan | None:
        """刚才说的那一套，现在好多少；多出来的位置补上最好的。已经摆好了、摆不成了、要换下的人刚升了星的是 None：升了星要重新比。"""
        told, heirs, left = self._told
        _, off, new = self._passed(case, heirs)
        can = set(heirs) <= set(case.heirs) and told <= {*case.board, *case.spare} and case.fixed - set(off) <= told and set(new) <= told and not told & set(off)
        if not can or any(case.star.get(u, 1) > star for u, star in left.items()) or told == set(case.board) or not len(case.board) <= len(told) <= len(case.board) + case.free:
            return None
        plan = self._fill(case, heirs, sorted(told))
        return plan if plan.gain > -math.inf else None

    def _first(self, case: _Case, plan: _Plan) -> Ways:
        """离这一套差得多的时候，先换哪几个：换了马上好得最多的，一次最多上 MOST_OUT 个。换一两个看不出好的，只能一起换。"""
        into, out = [u for u in plan.units if u not in case.board], [u for u in case.board if u not in plan.units]
        olds, news = [old for old, _ in plan.heirs], [new for _, new in plan.heirs if new not in case.board]
        if len(into) <= MOST_OUT:
            return tuple(out), tuple(into)
        ways = [((*olds, *off), (*news, *on)) for n in range(1, MOST_OUT - len(news) + 1) for on in combinations([u for u in into if u not in news], n)
                for off in combinations([u for u in out if u not in olds], max(0, n + len(news) - len(olds) - case.free))]
        if not ways:
            return tuple(out), tuple(into)
        gains = self._gains(case, self._sheet(case, plan.leads), [_after(case.board, *way) for way in ways])
        return ways[int(gains.argmax())] if gains.max() >= LEAST else (tuple(out), tuple(into))

    def _gain(self, case: _Case, leads: Leads, out: Sequence[str], into: Sequence[str]) -> float:
        """照这个主 C、主坦，换这几个好多少。"""
        return float(self._gains(case, self._sheet(case, leads), [_after(case.board, out, into)])[0])

    def _gains(self, case: _Case, sheet: Sheet, boards: np.ndarray | Sequence[Sequence[str]]) -> np.ndarray:
        """每一套比现在场上的好多少分，多换一个人扣一点。"""
        rows = boards if isinstance(boards, np.ndarray) else sheet.rows(*boards)
        if not len(rows):
            return np.zeros(0)
        before = float(self._sheet(case, case.leads).score(sheet.rows(case.board))[0])
        return sheet.score(rows) - before - EFFORT * np.maximum(0, rows @ np.array([u not in case.board for u in sheet.units], float) - 1)

    def _sheet(self, case: _Case, leads: Leads) -> Sheet:
        """这份局面里各样东西值几分。"""
        key = case.board, case.spare, case.stars, case.emblems, case.free, case.future, case.ends, case.paying, case.points, leads
        if self._sheets.get(key) is None:
            if len(self._sheets) > SHEETS:
                self._sheets.clear()
            self._sheets[key] = self._draw(case, leads)
        return self._sheets[key]

    def _draw(self, case: _Case, leads: Leads) -> Sheet:
        units, star, points, info = (*case.board, *case.spare), case.star, case.points, self.snap.units
        emblems = Counter(t for t in case.emblems if t in self.perks)
        joins = np.array([[(star.get(u, 1) if t in self.starred else 1) if t in self._traits[u] else 0 for t in self._order] for u in units], float)
        own = np.array([self._worth(u, star, points, u in leads) + BODY + points.ending * case.later.get(u, 0.0) for u in units])
        pairs = np.array([[self.bonds.pair(a, b) if a != b else 0.0 for b in units] for a in units]) if self.bonds else np.zeros((len(units), len(units)))
        need = tuple(math.ceil((len(case.board) + case.free) * least - 1e-9) for least in (FRONT, BACK))
        return Sheet(units, own, joins.reshape(len(units), len(self._order)), np.array([emblems[t] for t in self._order], float), self._values(case, leads), pairs,
                     points.bond if self.bonds else 0.0, np.array([(self._front(u), not info[u].tank) for u in units], float), need, points.short)

    def _values(self, case: _Case, leads: Leads) -> np.ndarray:
        """每种羁绊有几个人时值几分。"""
        out, ends, paying = np.zeros((len(self._order), CROWD + 1)), dict(case.ends), dict(case.paying)
        for row, trait in zip(out, self._order):
            points = self.snap.traits[trait].breakpoints
            tiers = [sum(n >= least for least in points) for n in range(CROWD + 1)]
            if self.perks[trait].money:
                row[:] = [-PAYING * max(0, paying.get(trait, 0) - tier) for tier in tiers]
                continue
            eaten = bool(self.eaters(leads, trait))
            each, extra = case.points.helps if eaten else case.points.idle, case.points.lasts[not eaten]
            for n, tier in enumerate(tiers):
                people = max((least for least in points[:tier] if least > 1), default=0)
                row[n] = each * people / 2 + self.perks[trait].gives * tier + (case.points.alone if tier and points[0] == 1 else 0.0)
                row[n] += extra * sum(chance * min(tier, end) for end, chance in ends.get(trait, ()))
        return out

    def _front(self, unit: str) -> bool:
        """站前排的。"""
        return self.snap.units[unit].tank or self.snap.units[unit].range <= 1

    def tiers(self, units: Iterable[str], stars: Mapping[str, int], emblems: Iterable[str] = ()) -> dict[str, int]:
        """每种羁绊开到第几档，没开的不写。只有一个人有的独特羁绊跟着人走，不算。"""
        out = {}
        for trait, count in self.counts(units, stars, emblems).items():
            tier = sum(count >= least for least in self.snap.traits[trait].breakpoints)
            if tier:
                out[trait] = tier
        return out

    def counts(self, units: Iterable[str], stars: Mapping[str, int], emblems: Iterable[str] = ()) -> Counter[str]:
        """每种羁绊几个人；K/DA 数的是星级。"""
        out = Counter(t for t in emblems if t in self.perks)
        for u in units:
            for t in self._traits[u]:
                out[t] += stars.get(u, 1) if t in self.starred else 1
        return out

    def eaters(self, leads: Leads, trait: str) -> tuple[str, ...]:
        """主 C、主坦里谁吃得到这个羁绊。"""
        return tuple(u for u in leads if u and self.perks[trait].helps(trait, self.snap.units[u]))

    # ---- 写成话 ----

    def _swap(self, case: _Case, out: Sequence[str], into: Sequence[str], gain: float, leads: Leads) -> Swap:
        good, bad = self._reasons(case, out, into, leads)
        return Swap(tuple(into), tuple(out), round(gain, 2), good, bad)

    def _reasons(self, case: _Case, out: Sequence[str], into: Sequence[str], leads: Leads) -> Ways:
        """(好在哪, 代价是什么)。"""
        snap, star = self.snap, case.star
        there = _after(case.board, out, into)
        was, now = (self.tiers(units, star, case.emblems) for units in (case.board, there))
        # 一个人就能开的那一档，谁上谁有，不值得说
        told = sorted((t for t in {*was, *now} if max(was.get(t, 0), now.get(t, 0)) > (snap.traits[t].breakpoints[0] == 1)), key=lambda t: (not self.eaters(leads, t), snap.name(t)))
        spell = lambda t, tier: f"{snap.name(t)} {snap.traits[t].breakpoints[tier - 1]}"  # noqa: E731
        good, bad = [], []
        opened: dict[tuple[str, ...], list[str]] = {}
        for t in told:
            if now.get(t, 0) > was.get(t, 0):
                opened.setdefault(self.eaters(leads, t), []).append(spell(t, now[t]))
            elif now.get(t, 0) < was.get(t, 0):
                bad.append(f"{spell(t, was[t])} 降到 {snap.traits[t].breakpoints[now[t] - 1]}" if t in now else f"{spell(t, was[t])} 没了")
        good += [(f"给{'、'.join(map(snap.short_name, who))}" if who else "") + f"多开 {'、'.join(names)}" for who, names in opened.items()]
        a, b = (sorted(map(snap.unit_cost, side)) for side in (out, into))
        if len(a) == len(b) and sum(a) != sum(b):
            (good if sum(b) > sum(a) else bad).append(f"{'、'.join(map(str, a))} 费换成 {'、'.join(map(str, b))} 费")
        if len(out) == len(into) == 1:
            kept = [spell(t, now[t]) for t in told if t in self._traits[out[0]] and now.get(t, 0) >= was.get(t, 0) > 0]
            if kept and not bad:
                good.append(f"{'、'.join(kept[:2])} 还在")
        ends = [snap.short_name(u) for u in into if u in case.pick]
        if ends:
            good.append(("" if len(ends) == len(into) else f"{'、'.join(ends)} ") + "首选最后也要上")
        friends = next(((u, found) for u in into if (found := self.bonds.friends(u, there))), None)
        if friends:
            good.append(f"{snap.short_name(friends[0])} 和 {'、'.join(map(snap.short_name, friends[1]))} 搭得好")
        best, was_best = (max((star.get(u, 1) for u in side), default=1) for side in (into, out))
        if best > was_best:
            good.append(f"{'、'.join(snap.short_name(u) for u in into if star.get(u, 1) == best)} 已经 {best} 星")
        fewer = sorted((star.get(u, 1) for u in out if star.get(u, 1) > best), reverse=True)
        if fewer:
            bad.append(f"少{'一个' if len(fewer) == 1 else f' {len(fewer)} 个'} {fewer[0]} 星")
        if not good:
            front = sum(self._front(u) for u in into) - sum(self._front(u) for u in out)
            good += [f"先补{'一' if len(into) - len(out) == 1 else ' 2 '}个人"] if len(into) > len(out) else ["前排不够，补一个"] if front > 0 else ["后排不够，补一个"] if front < 0 else []
        return tuple(good), tuple(bad)

    def _why_not(self, case: _Case, into: Sequence[str] = ()) -> str:
        """手里有张贵的牌，可是不值得换上去：说一句为什么，免得以为没看见。"""
        snap = self.snap
        dear = [u for u in case.spare if u not in into and snap.unit_cost(u) >= DEAR]
        if not dear or not case.leaving or case.free:
            return ""
        unit = max(dear, key=lambda u: (u in case.pick, snap.unit_cost(u), u))
        gain, worst = max((self._gain(case, case.leads, (u,), (unit,)), u) for u in case.leaving)
        bad = self._reasons(case, (worst,), (unit,), case.leads)[1]
        return f"{snap.short_name(unit)} 先不上：换下 {snap.short_name(worst)}，{'、'.join(bad)}，不划算" if gain < LEAST and bad else ""


def _after(board: Sequence[str], out: Sequence[str], into: Sequence[str]) -> tuple[str, ...]:
    """换完以后场上是谁。"""
    return *(u for u in board if u not in out), *into


def swap_text(swap: Swap, name: Callable[[str], str], up: bool = False) -> str:
    """一句话：上谁换下谁，好在哪、代价是什么。up：照升一级以后的位置算的。"""
    into, out = ("、".join(map(name, side)) for side in (swap.into, swap.out))
    head = f"换下 {out}" if not swap.into else f"{into} 换下 {out}" if len(swap.out) == len(swap.into) else \
        ("升完" if up else "" if swap.out else "还有空位，") + f"上 {into}" + (f"，换下 {out}" if out else "")
    return head + (f"：{'，'.join(swap.good)}" if swap.good else "") + (f"。代价是 {'、'.join(swap.bad)}" if swap.bad else "")


def heir_text(stand: Stand, name: Callable[[str], str]) -> str:
    """装备交给谁。没有要交的是空。"""
    return "；".join(f"{name(old)} 的装备交给 {name(new)}（卖掉 {name(old)}，装备就回到装备栏）" for old, new in stand.heirs)
