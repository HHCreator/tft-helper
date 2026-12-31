"""场上怎么摆（开发者功能）：手里的、商店里买得起的，换一两个上场，现在就更能打。

过渡不是一直上那几个打工的人，要看着场上的临时主 C、主坦：来了更贵的牌，或者换一个人能给主 C 多开一个输出羁绊、
给主坦多开一个肉羁绊，就换。换不换要取舍，几样东西都折成分来比：

- 星级、费用：每升一星 STAR 分，每贵一费 COST 分，整局一样；
- 羁绊：多开一档，主 C、主坦吃得到的算 helps 分，吃不到的算 idle 分。给钱的羁绊帮不上打架，不叫人去开；已经开着的攒到一半，也不叫人拆；
- 搭配：两两之间搭得好的加分，不搭的扣分（bonds.py）。每个人和别人平均每好一名算 bond 分，没有数据就不算；
- 首选最后也要他的，加 ending 分：早晚要上，来了就不用再上打工的了。首选最后也要开的羁绊，每档至少算 LASTING 分。

后三样分两段算：过渡的时候（EARLY）羁绊和搭配算得重；四阶段起（LATE）照最后的阵容摆，首选要的人算得重，别的羁绊和搭配算得轻。

所以 1 星的一费换成三费，羁绊不少就该换；2 星（商店里正好凑得齐的也算）的一费换成 1 星的三费不划算，除非还能多开羁绊。
说过换谁，好得差不多就还是他（STICK），不为多零点几分改口；搜牌时一闪而过的商店也不算（now.py 的 shelf）。

临时主 C、主坦身上带着装备，平时不换他们；首选少不了的那几个（名字里的、主 C、主坦）上了场，也不换下。首选的主 C、主坦来了，而且不比他们差，才说把装备交过去：
主 C、主坦的星级和费用算双份（装备是照他们的底子放大的），交过去更好才说。正在凑首选的解锁条件的人也不拆。

分量是照录像里每回合的输赢定的，换赛季不用改；哪种羁绊帮谁照说明里的字认，没有说明的和光看字会认错的写在 FIXES，换赛季要看一遍。

不联网、不碰界面。
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, replace
from functools import cached_property
from itertools import combinations
from typing import Callable, Iterable, Iterator, Mapping, Sequence

from tft_helper import itemplan
from tft_helper.data.models import Trait, Unit
from tft_helper.data.pairs import Pairs
from tft_helper.dev.bonds import Bonds
from tft_helper.dev.follow import held
from tft_helper.dev.routes import Planner, Route
from tft_helper.vod.board import TraitTable
from tft_helper.vod.game import Round, star_guess
from tft_helper.vod.now import Now
from tft_helper.vod.unlock import wanted

STAR, COST = 1.7, 0.6         # 升一星、贵一费各算几分
PAYING = 100.0                # 给钱的羁绊已经开着，少一档扣这么多：等于不许
BODY = 0.7                    # 多上一个人，光是人就值这么多
SHARED = 0.2                  # 首选不要、别的列着的路要他
LASTING = 1.3                 # 多开一档羁绊，首选最后也要开到这一档的，至少算这么多
UNBALANCED = 0.5              # 前排（后排）每少一个
FRONT, BACK = 0.4, 0.3        # 场上至少这么大比例是前排、是后排
EFFORT = 0.15                 # 每多换一个人要多出这么多分：分数差不多就少换几个
SPEND, INTEREST = 0.05, 0.3   # 从商店买首选用不上的：每块钱扣这么多，买了利息会少的，每少一块再扣这么多
LEAST = 0.4                   # 多出这么多分才说
STICK, STILL = 0.5, 0.2       # 刚才说的换法，比现在最好的差不到这么多分、换了还能多出这么多分，就还是它
SAME = 0.7                    # 刚才说的临时主坦，底子差不到这么多分（贵一费）就还是他
FEWER = 3.0                   # 秒：场上的人几星是照买过几张估的，估少了多半过一两秒又估回来，要这么久都是少的才算
MOST_OUT, MOST_FREE = 2, 2    # 一次最多换下几个、最多补几个空位
AGAIN = 1                     # 换完还有更好的，再接着换几次：后期的牌来了好几张时，差不多是现组一个阵容
MOST_TRIED = 8                # 手里、商店里最多试几个人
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
    """前后不一样的几样各算几分。"""

    helps: float                         # 多开一档羁绊，主 C、主坦吃得到的
    idle: float                          # 他们吃不到的
    bond: float                          # 搭配，每个人和别人平均每好一名
    ending: float                        # 首选最后也要他


EARLY, LATE = Weights(1.3, 1.0, 1.6, 0.5), Weights(0.6, 0.5, 0.5, 1.5)
LATE_FROM = (4, 1)                                      # 从这回合起照后一套算

Leads = tuple[str, str]                                 # (主 C, 主坦)，没有是空
Ways = tuple[tuple[str, ...], tuple[str, ...]]          # (换下谁, 上谁)
Heirs = tuple[tuple[str, str], ...]                     # ((现在带着装备的, 该换成谁带), ……)


@dataclass(frozen=True)
class Perk:
    """一种羁绊帮谁。"""

    damage: bool = True
    tough: bool = False
    team: bool = False                   # 全队都有，不然只有自己人有
    money: bool = False                  # 给钱、攒奖励的，帮不上打架
    kind: str = ""                       # 只帮物理的（“物理”）、只帮魔法的（“魔法”）；谁都帮是空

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
    buy: tuple[str, ...] = ()            # 其中要从商店里买的


@dataclass(frozen=True)
class Stand:
    """场上现在怎么样，怎么摆更好。"""

    carry: str                           # 临时主 C、主坦：没有是空
    tank: str
    units: tuple[str, ...]               # 换好以后场上是谁；没什么可换的就是现在的
    swap: Swap | None = None
    no: str = ""                         # 手里有张贵的，可是不值得换：为什么
    heirs: Heirs = ()                    # 装备该交给谁
    up: bool = False                     # 照升一级以后的位置和钱算的


@dataclass(frozen=True)
class _Case:
    """一份局面：谁在场上、还能上谁、各几星。局面没变就不用再算。"""

    board: tuple[str, ...]
    spare: tuple[str, ...]               # 备战席上的和商店里买得起的，值得试的在前
    stars: tuple[tuple[str, int], ...]
    emblems: tuple[str, ...]
    price: tuple[tuple[str, int], ...]   # spare 里要花钱买的 → 一共几块
    gold: int
    free: int                            # 还空着几个位置
    leads: Leads                         # 临时主 C、主坦
    fixed: frozenset[str]                # 不能换下去的
    pick: frozenset[str]                 # 首选最后要谁
    others: frozenset[str]               # 别的列着的路要谁
    ends: tuple[tuple[str, int], ...]    # 首选最后开的羁绊 → 第几档
    paying: tuple[tuple[str, int], ...]  # 开着的给钱的羁绊 → 第几档
    heirs: Heirs = ()                    # 首选的主 C、主坦已经在手里，可以接过装备
    up: bool = False                     # 照升一级以后算的
    points: Weights = EARLY

    @cached_property
    def star(self) -> dict[str, int]:
        return dict(self.stars)

    @cached_property
    def cost(self) -> dict[str, int]:
        return dict(self.price)

    @cached_property
    def last(self) -> dict[str, int]:
        return dict(self.ends)

    @property
    def leaving(self) -> list[str]:
        return [u for u in self.board if u not in self.fixed]

    def moved(self, out: Sequence[str], into: Sequence[str]) -> _Case:
        """换完以后的局面。刚换上去的不再换下来。"""
        return replace(self, board=(*(u for u in self.board if u not in out), *into), spare=tuple(u for u in self.spare if u not in into),
                       fixed=self.fixed | set(into), free=max(0, self.free + len(out) - len(into)), gold=self.gold - sum(self.cost.get(u, 0) for u in into))


class Lineup:
    """照一份数据算场上怎么摆。pairs 是搭配数据，没有也能算。"""

    def __init__(self, planner: Planner, table: TraitTable, pairs: Pairs | None = None) -> None:
        self.planner, self.snap, self.bonds = planner, planner.snap, Bonds(pairs)
        self.perks = {t.id: perk(t) for t in self.snap.traits.values() if not t.unique}
        self.starred = table.starred
        self._traits = {u.id: tuple(t for t in u.traits if t in self.perks) for u in self.snap.units.values()}
        self._known: tuple[_Case, Stand] | None = None
        self.forget()

    def forget(self) -> None:
        """新的一局：刚才说的都不算了。"""
        self._leads: Leads = "", ""
        self._stars: dict[str, tuple[int, float]] = {}                                   # 场上的人 → (几星, 最近一次这么估是第几秒)
        self._told: tuple[tuple[str, ...], tuple[str, ...], Heirs] = (), (), ()          # 刚才说的换法：(换下谁, 上谁, 装备交给谁)

    def look(self, now: Now, routes: Sequence[Route], xp: int | None = None) -> Stand | None:
        """场上是谁还不知道时是 None。xp：这回合该升级的，照花了这么多块、多一个位置以后算。"""
        case = self._case(now, routes, xp)
        if case is None:
            return None
        self._leads = case.leads
        if self._known is None or self._known[0] != case:
            self._known = case, self._best(case)
        return self._known[1]

    def more(self, now: Now, routes: Sequence[Route]) -> Swap | None:
        """升一级、多一个位置，手里的上谁最好。没人可上是 None。"""
        case = self._case(now, routes)
        owned = [u for u in case.spare if u not in case.cost] if case else []
        if not owned:
            return None
        gain, unit = max((self._gain(case, (), (u,)), u) for u in owned)
        return self._swap(case, (), (unit,), gain, case.leads)

    # ---- 局面 ----

    def _case(self, now: Now, routes: Sequence[Route], xp: int | None = None) -> _Case | None:
        units = self.snap.units
        last = next((r for r in reversed(now.rounds) if r.board), None)
        board = tuple(u for u in (last.board.units if last else ()) if u in units)
        if last is None or not board:
            return None
        gold, copies = max(0, (now.gold or 0) - (xp or 0)), now.hand.copies or {}
        for_sale = {u: min(n, gold // units[u].cost) for u, n in Counter(now.shelf).items() if u in units and units[u].traits and units[u].cost > 0}
        own = {u: self._steady(u, max(star_guess(copies.get(u, 1)), last.stars.get(u, 1)), now.t) for u in board}
        stars = {u: max(own[u], star_guess(copies.get(u, 1) + for_sale.get(u, 0))) for u in board}      # 商店里就凑得齐的，当作已经升了：tips.py 会叫他买
        spare, price = {}, {}
        for u in dict.fromkeys((*sorted(held(now.hand)), *for_sale)):
            have, more = copies.get(u, int(u in now.hand.on)), for_sale.get(u, 0)
            if u in board or u not in units or not units[u].traits or not have + more:
                continue
            need = more if not have or star_guess(have + more) > star_guess(have) else 0         # 手里有的，买了能升星才买
            spare[u] = star_guess(have + need)
            if need:
                price[u] = need * units[u].cost
        pick, listed = routes[0].comp if routes else None, frozenset(u for r in routes[1:] for u in r.comp.units)
        leads = self.leads(now.rounds, board, own)
        core = {*self.planner.main(pick), *itemplan.main_units(self.snap, pick, self.planner.generic)} if pick else set()
        fixed = {u for u in (*leads, *core) if u} | set(last.board.doubtful())       # 在不在场上都没把握的，也别叫人换下
        for goal in self.planner.main(pick) if pick else ():
            if goal in now.hand.sealed:                                               # 正在凑条件的，别拆
                fixed |= set(wanted(units[goal], board, self.snap))
        free = min(MOST_FREE, max(0, (now.level or 0) + (xp is not None) - max(last.size or 0, len(board))))
        everyone, emblems = {**spare, **stars}, tuple(last.board.emblems)
        paying = tuple(sorted((t, tier) for t, tier in self.tiers(board, stars, emblems).items() if self.perks[t].money))
        case = _Case(board, tuple(spare), tuple(sorted(everyone.items())), emblems, tuple(sorted(price.items())), gold, free, leads, frozenset(fixed),
                     frozenset(pick.units) if pick else frozenset(), listed, tuple((t.id, t.level) for t in pick.traits) if pick else (),
                     paying, self._heirs(pick, leads, everyone, price), xp is not None, LATE if now.hand.now >= LATE_FROM else EARLY)
        return replace(case, spare=tuple(sorted(spare, key=lambda u: (-self._alone(case, u), u))[:MOST_TRIED]))      # 单独换上去都不划算的先不试

    def _steady(self, unit: str, star: int, t: float) -> int:
        """几星：多了马上算，少了等一等。"""
        had, at = self._stars.get(unit, (0, t))
        if star >= had or t >= at + FEWER:
            self._stars[unit] = had, at = star, t
        return had

    def _worth(self, unit: str, stars: Mapping[str, int]) -> float:
        """这个人的底子：费用和星级。"""
        return COST * (self.snap.units[unit].cost - 1) + STAR * (stars.get(unit, 1) - 1)

    def leads(self, rounds: Sequence[Round], board: Sequence[str], stars: Mapping[str, int]) -> Leads:
        """(临时主 C, 临时主坦)。主 C 是最近几次打的时候，伤害平均排得最前的输出；主坦是最硬的坦克。差不多的，还是刚才说的那个。"""
        fights = [list(r.fought) for r in rounds if r.fought][-FIGHTS:]

        def rank(unit: str) -> float:
            seen = [f.index(unit) for f in fights if unit in f]
            return sum(seen) / len(seen) if seen else math.inf

        carries = [u for u in board if not self.snap.units[u].tank]
        tanks = [u for u in board if self.snap.units[u].tank]
        worth = lambda u: self._worth(u, stars) + SAME * (u in self._leads)  # noqa: E731
        return (min(carries, key=lambda u: (rank(u), -worth(u), u), default=""),
                min(tanks, key=lambda u: (-worth(u), rank(u), u), default=""))

    def _heirs(self, pick, leads: Leads, stars: Mapping[str, int], price: Mapping[str, int]) -> Heirs:
        """首选的主 C、主坦已经在手里，而且不比现在带装备的差：装备可以交给他。装备不是一路的不算；现在带着的最后也要上的，卖不得。"""
        units, out = self.snap.units, []
        for old, new in zip(leads, itemplan.main_units(self.snap, pick, self.planner.generic) if pick else ()):
            if old and new in stars and new not in price and new != old and old not in pick.units and units[old].tank == units[new].tank:
                if (units[old].tank or units[old].role[:2] == units[new].role[:2]) and self._worth(new, stars) >= self._worth(old, stars):
                    out.append((old, new))
        return tuple(out)

    # ---- 比 ----

    def _best(self, case: _Case) -> Stand:
        """装备交不交、换哪几个最好。"""
        tried = [self._grow(case, chosen) for n in range(len(case.heirs) + 1) for chosen in combinations(case.heirs, n)]
        gain, out, into, leads, heirs = max(tried, key=lambda x: x[0])
        again = self._again(case)
        if again and again[0] >= max(STILL, gain - STICK):
            gain, out, into, leads, heirs = again
        self._told = out, into, heirs
        if not (out or into):
            return Stand(*case.leads, case.board, None, self._why_not(case), up=case.up)
        return Stand(*leads, case.moved(out, into).board, self._swap(case, out, into, gain, leads), self._why_not(case, into), heirs, case.up)

    def _again(self, case: _Case) -> tuple[float, tuple[str, ...], tuple[str, ...], Leads, Heirs] | None:
        """刚才说的那样换，现在好多少。已经换了、换不成了是 None。"""
        out, into, heirs = self._told
        old = {a for a, _ in heirs}
        can = set(heirs) <= set(case.heirs) and set(out) <= {*case.leaving, *old} and set(into) <= set(case.spare) and len(into) - len(out) <= case.free
        if not (out or into) or not can or sum(case.cost.get(u, 0) for u in into) > case.gold:
            return None
        leads = tuple(dict(heirs).get(u, u) for u in case.leads)
        return self._gain(case, out, into, leads=leads), out, into, leads, heirs

    def _grow(self, case: _Case, heirs: Heirs) -> tuple[float, tuple[str, ...], tuple[str, ...], Leads, Heirs]:
        """装备照 heirs 交好以后，换哪几个最好。先找换一两个的；换完还有更好的，再接着换。"""
        out, into = tuple(old for old, _ in heirs), tuple(new for _, new in heirs if new not in case.board)      # 卖掉原来带着的，装备才拿得回来
        now = case.moved(out, into)
        now = replace(now, leads=tuple(dict(heirs).get(u, u) for u in case.leads), fixed=now.fixed | {new for _, new in heirs})
        for _ in range(1 + AGAIN):
            off, on = self._step(now)
            if not on:
                break
            now, out, into = now.moved(off, on), out + off, into + on
        return self._gain(case, out, into, leads=now.leads), out, into, now.leads, heirs

    def _step(self, case: _Case) -> Ways:
        best, found = LEAST, ((), ())
        before = self._score(case, case.board, case.leads)
        for out, into in self._ways(case):
            gain = self._gain(case, out, into, before)
            if gain > best + 1e-9:
                best, found = gain, (out, into)
        return found

    def _ways(self, case: _Case) -> Iterator[Ways]:
        """空位先补上；一次最多换下 MOST_OUT 个。"""
        for n in range(1, MOST_OUT + case.free + 1):
            for into in combinations(case.spare, n):
                if sum(case.cost.get(u, 0) for u in into) <= case.gold:
                    for size in range(max(0, n - case.free), min(n, MOST_OUT) + 1):
                        yield from ((out, into) for out in combinations(case.leaving, size))

    def _gain(self, case: _Case, out: Sequence[str], into: Sequence[str], before: float | None = None, leads: Leads | None = None) -> float:
        before = self._score(case, case.board, case.leads) if before is None else before
        spent = sum(case.cost.get(u, 0) for u in into if u not in case.pick)
        fewer = min(5, case.gold // 10) - min(5, (case.gold - spent) // 10)
        after = self._score(case, (*(u for u in case.board if u not in out), *into), leads or case.leads)
        return after - before - EFFORT * max(0, len(into) - 1) - SPEND * spent - INTEREST * fewer

    def _alone(self, case: _Case, unit: str) -> float:
        """只换上他一个，最多好多少。"""
        ways = [*([()] if case.free else []), *((u,) for u in case.leaving)]
        return max((self._gain(case, out, (unit,)) for out in ways), default=-math.inf)

    def _score(self, case: _Case, units: Sequence[str], leads: Leads) -> float:
        info, star, points = self.snap.units, case.star, case.points
        total = sum(self._worth(u, star) for u in (*units, *(u for u in leads if u in units)))
        total += sum(BODY + (points.ending if u in case.pick else SHARED if u in case.others else 0.0) for u in units)
        tiers = self.tiers(units, star, case.emblems)
        for trait, tier in tiers.items():
            if not self.perks[trait].money:
                each, lasting = points.helps if self.eaters(leads, trait) else points.idle, min(tier, case.last.get(trait, 0))
                total += lasting * max(LASTING, each) + (tier - lasting) * each
        total -= sum(PAYING * max(0, tier - tiers.get(trait, 0)) for trait, tier in case.paying)
        if self.bonds:
            total += points.bond * self.bonds.total(units)
        front = sum(map(self._front, units))
        back = sum(not info[u].tank for u in units)
        return total - UNBALANCED * (max(0, math.ceil(FRONT * len(units)) - front) + max(0, math.ceil(BACK * len(units)) - back))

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
        return Swap(tuple(into), tuple(out), round(gain, 2), good, bad, tuple(u for u in into if u in case.cost))

    def _reasons(self, case: _Case, out: Sequence[str], into: Sequence[str], leads: Leads) -> Ways:
        """(好在哪, 代价是什么)。"""
        snap, star = self.snap, case.star
        there = case.moved(out, into).board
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
        dear = [u for u in case.spare if u not in into and u not in case.cost and snap.unit_cost(u) >= DEAR]
        if not dear or not case.leaving or case.free:
            return ""
        unit = max(dear, key=lambda u: (u in case.pick, snap.unit_cost(u), u))
        gain, worst = max((self._gain(case, (u,), (unit,)), u) for u in case.leaving)
        bad = self._reasons(case, (worst,), (unit,), case.leads)[1]
        return f"{snap.short_name(unit)} 先不上：换下 {snap.short_name(worst)}，{'、'.join(bad)}，不划算" if gain < LEAST and bad else ""


def swap_text(swap: Swap, name: Callable[[str], str], up: bool = False) -> str:
    """一句话：上谁换下谁，好在哪、代价是什么。up：照升一级以后的位置算的。"""
    into = "、".join(f"{name(u)}{'（买）' if u in swap.buy else ''}" for u in swap.into)
    out = "、".join(map(name, swap.out))
    head = f"换下 {out}" if not swap.into else f"{into} 换下 {out}" if len(swap.out) == len(swap.into) else \
        ("升完" if up else "" if swap.out else "还有空位，") + f"上 {into}" + (f"，换下 {out}" if out else "")
    return head + (f"：{'，'.join(swap.good)}" if swap.good else "") + (f"。代价是 {'、'.join(swap.bad)}" if swap.bad else "")


def heir_text(stand: Stand, name: Callable[[str], str]) -> str:
    """装备交给谁。没有要交的是空。"""
    return "；".join(f"{name(old)} 的装备交给 {name(new)}（卖掉 {name(old)}，装备就回到装备栏）" for old, new in stand.heirs)
