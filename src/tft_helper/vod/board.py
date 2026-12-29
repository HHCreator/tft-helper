"""棋盘上是谁：不认 3D 模型，用亲眼看到的头像、羁绊栏的数字、场上人数和买过的牌推。

每回合打完有几秒伤害统计，上面有自己上场的英雄头像（最多 9 个，有时不全），结算页上也有：这些是一定在场的。
没看到头像的回合、头像没显示全的，靠下面两步补上：

1. candidates()：羁绊栏写着每个羁绊有几个不重复的英雄，把加起来和它一模一样的组合全找出来；看到头像的一定在里面。
   前期通常只有一两种，后期没激活的羁绊显示不全（最多 9 行），可能有几十上百种。
2. solve_game()：整局一起看。上回合在场的多半还在，新上场的多半是刚买的，好几回合前买了又一直没上的多半已经卖了。
   把每回合的组合前后连起来，找最说得通的一条线，并算出每个英雄有几成把握。

几个特别的地方：
- K/DA 数的是星级总和，不是人数；合奏算哪些英雄每局不一样，MetaTFT 的表里没有，这一行不用；
- 萨勒芬妮升级后独特羁绊会换名字（独立音乐人 → 明日新星 → 超级巨星），都算她；
- 纹章会多算一个人：没有纹章说不通时，再试“某个羁绊有纹章”；伤害统计里一个不少都看到了，多出来的只能是纹章、海克斯给的；
- 羁绊完全一样的英雄（比如伊莉丝和希瓦娜）只能靠买牌的时间来猜，把握会低一些。
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from functools import reduce
from itertools import combinations_with_replacement, product
from operator import and_
from typing import Collection, Iterable, Mapping, Sequence

import numpy as np

from tft_helper.data.snapshot import Snapshot

MAX_SOLUTIONS = 600
MAX_STEPS = 60_000
# 正在打的时候（TraitTable.quick），每看一眼都要把前面的回合重算一遍，不能慢：羁绊栏的数字一个都没读出来时什么组合都对得上，
# 算十几秒也算不出名堂。所以一份羁绊栏最多看这么多次英雄（零点几秒），留这么多种组合，算过的记着
QUICK_LOOKS, QUICK_OPTIONS, QUICK_KEPT = 300_000, 1500, 400
STARS = 3
MAX_ON_BOARD = 12          # 最高一档比这还多的羁绊，数的肯定不是人（K/DA 最高 21）
MAX_HIDDEN = 8             # 羁绊栏 9 行以外最多还有几个：现在的阵容里最多 4 个，过渡的棋盘杂一点
UNREAD = 0.2               # 栏底没读到还有几个，组合里却有没显示的羁绊：多半是被挡住了，也可能真的没有，可信度打这个折
OLD_FIRST = 3              # 名字说明写一个人就激活、画面上却没激活的羁绊，是旧版本的录像：海之歌现在 1 个，19.1 的录像里要 3 个

# 下面这些分数都是“对数几率”（几率取自然对数，0 = 一半一半），按 2026-12-21 的 8 局真实对局、约 3300 次
# “这个英雄这回合在不在场”统计出来的：上回合在场的这回合 92% 还在，这回合刚买的 32% 直接上场，
# 三回合以前买的、一直没上场的只有不到 1% 会上场。
KEEP = {0: 1.2, 1: 1.9, 2: 2.3, 3: 3.4, 6: 4.5}      # 上回合在场，按买过几张
ENTER_NEW = {1: -0.8, 2: -0.6, 3: 0.2}               # 这回合刚买的，按买过几张
ENTER_RECENT, ENTER_OLD, ENTER_NEVER = -2.9, -4.8, -6.2   # 一两回合前买的；更早买的；没见他买过
ENTER_MAYBE = -1.8                                   # 这回合可能买过（几张里不知道是哪一张）
RECENT_ROUNDS = 2
SOON = 4                                                # 没看到伤害统计的回合，往后看这么多回合里下一次看到的
TOO_DEAR = -1.0                                      # 没买过，而且这个等级还刷不出这么贵的：每贵一费
BOUGHT_ON_BOARD, NOT_BOUGHT_ON_BOARD = 1.7, -0.1     # 场上有的更常继续买
LEAVE_EASIER = (0.0, -0.5, 0.0, 1.0, 3.3, 6.3, 9.3)  # 一回合换下几个：大搜之后常常一次换掉四五个，不算稀奇
TOO_FEW, TOO_MANY = -1.5, -6.0                       # 不重复的英雄比人数少一个（带了两个同名的）；比人数还多一个
KNOWN_EMBLEM, GUESSED_EMBLEM = -0.3, -6.5            # 新戴上一个见过的纹章；新戴上一个没见过的
SAME_EMBLEMS = 3                                        # 同一样纹章最多几枚，再多就是羁绊栏的数字读错了
DROP_EMBLEM = -1.5                                   # 戴着的纹章没了（英雄换下去了）
MISSING_SURE = -12.0                                 # 看到了在场的英雄，组合里却没有：每少一个；一个不少都看到了，组合里还多出来的：每多一个
MISREAD = -4.0                                       # 看到的英雄和羁绊栏对不上，要假设有一行读错了
SURE = 0.85
# 每一级商店里开始能刷出几费（再高的不靠海克斯之类拿不到）
MAX_COST_AT = {1: 1, 2: 1, 3: 3, 4: 3, 5: 4, 6: 5}


@dataclass(frozen=True)
class TraitCount:
    """羁绊栏的一行。count 没读出来时是 None。"""

    trait: str
    count: int | None
    active: bool


@dataclass(frozen=True)
class TraitPanel:
    rows: tuple[TraitCount, ...]
    hidden: int = 0          # 9 行以外还有几个（“3+”）
    missing: int = 0         # 有几行看得见、但没认出是哪个羁绊
    covered: bool = False    # 9 行以外还有没有、有几个，看不到（主播把聊天叠在栏底）


@dataclass(frozen=True)
class Clue:
    """一回合里跟棋盘有关的线索。"""

    panels: tuple[tuple[TraitPanel, float], ...]                 # 读到的羁绊栏，和它在这回合占多大比例
    size: int                                                    # 场上人数，不知道时用等级
    bought: Mapping[str, int] = field(default_factory=dict)      # 上一次线索以后买了哪些、几张
    emblems: tuple[str, ...] = ()                                # 到这时为止见过的纹章（对应的羁绊）
    maybe: tuple[str, ...] = ()                                  # 买过其中一张，但不知道是哪张
    sure: tuple[str, ...] = ()                                   # 看到了、一定在场的（伤害统计、结算页上的头像）
    spare: int | None = None                                     # 除了看到的，最多还有几个没看到；没看到伤害统计是 None


@dataclass(frozen=True)
class Candidate:
    units: frozenset[str]
    emblems: tuple[str, ...]        # 要假设有这些羁绊的纹章才说得通
    weight: float                   # 这份羁绊栏占的比例
    agrees: bool = True             # 和羁绊栏每一行都对得上


@dataclass(frozen=True)
class BoardGuess:
    units: tuple[str, ...]                       # 费用从高到低
    chance: Mapping[str, float]                  # 每个英雄在场的把握
    emblems: tuple[str, ...] = ()
    options: int = 1                             # 光看羁绊栏有几种组合对得上
    seen: tuple[str, ...] = ()                   # 其中亲眼看到头像的
    agrees: bool = True                          # 看到头像的都在里面，和羁绊栏也每一行都对得上

    @property
    def sure(self) -> bool:
        return all(self.chance.get(u, 0.0) >= SURE for u in self.units)

    def doubtful(self) -> tuple[str, ...]:
        return tuple(u for u in self.units if self.chance.get(u, 0.0) < SURE)


@dataclass
class TraitTable:
    """反推要用的表，从 MetaTFT 的名字说明里整理出来。"""

    units: dict[str, frozenset[str]] = field(default_factory=dict)    # 能上场的英雄 → 羁绊
    cost: dict[str, int] = field(default_factory=dict)
    alias: dict[str, str] = field(default_factory=dict)               # 换了名字的独特羁绊 → 原来的
    loose: set[str] = field(default_factory=set)                      # 名单不全、不能拿来反推的羁绊
    starred: set[str] = field(default_factory=set)                    # 数星级总和的羁绊
    first: dict[str, int] = field(default_factory=dict)               # 第一档要几个人
    twins: dict[str, tuple[str, ...]] = field(default_factory=dict)   # 同名但羁绊不同的英雄（两个阿卡丽）
    quick: bool = False                                               # 正在打的时候用：算得快，见 QUICK_LOOKS
    known: dict[tuple, list["Candidate"]] = field(default_factory=dict, compare=False, repr=False)      # 算过的（quick 时才记）

    @classmethod
    def from_snapshot(cls, snap: Snapshot, quick: bool = False) -> "TraitTable":
        table = cls(quick=quick)
        by_name: dict[str, list[str]] = {}
        for unit in snap.champions():
            table.units[unit.id] = frozenset(unit.traits)
            table.cost[unit.id] = unit.cost
            by_name.setdefault(unit.name, []).append(unit.id)
        for ids in by_name.values():
            for ident in ids:
                table.twins[ident] = tuple(ids)
        members = Counter(t for traits in table.units.values() for t in traits)
        own = {_base(ident): t for ident, traits in table.units.items() for t in traits if members[t] == 1}
        for trait in snap.traits.values():
            table.first[trait.id] = trait.breakpoints[0]
            if members[trait.id] >= trait.breakpoints[0]:
                if trait.breakpoints[-1] > MAX_ON_BOARD:
                    table.starred.add(trait.id)
            elif _base(trait.id) in own and members[trait.id] == 0:
                table.alias[trait.id] = own[_base(trait.id)]
            else:
                table.loose.add(trait.id)
        return table

    def same_name(self, unit: str) -> tuple[str, ...]:
        return self.twins.get(unit, (unit,))


def _base(ident: str) -> str:
    """DA_Seraphine19_RisingStarTrait、DA_Seraphine19_Indie → DA_Seraphine19"""
    found = re.match(r"^[A-Za-z0-9]+_[A-Za-z]+\d+", ident)
    return found.group(0) if found else ident


# ---- 第一步：对得上羁绊栏的组合 ------------------------------------------------


@dataclass
class _Need:
    low: dict[str, int]       # 每个羁绊至少几个英雄
    high: dict[str, int]      # 最多几个
    hidden: int               # 没显示出来（或者没认出来）的羁绊最多几个
    hidden_active: bool       # 它们里面会不会有激活的：显示的 9 行全是激活的，或者有一行没认出来


def _needs(panel: TraitPanel, table: TraitTable, emblems: Counter[str], misread: str = "") -> _Need | None:
    """misread：假设这个羁绊的数字读错了，几个人都行。"""
    low: dict[str, int] = {}
    high: dict[str, int] = {}
    for row in panel.rows:
        trait = table.alias.get(row.trait, row.trait)
        if trait in table.loose:
            continue
        first = table.first.get(trait, 1)
        if trait == misread:
            low[trait], high[trait] = 0, 99
            continue
        if row.active and row.count is not None and row.count < first:       # 亮着，数字却不到第一档：没读准（金色的 16 读成 1），只知道不比这少
            a, b = max(1, row.count), 99
        elif trait in table.starred:
            if row.count is not None:
                a, b = -(-row.count // STARS), row.count
            else:
                a, b = 1, 99
        elif row.count is not None:
            a = b = row.count
        else:
            a, b = (first, 99) if row.active else (1, first - 1 if first > 1 else OLD_FIRST - 1)
        extra = emblems.get(trait, 0)
        a, b = max(0, a - extra), b - extra
        if b < 0:
            return None
        low[trait], high[trait] = a, b
    if any(e not in high for e in emblems):
        return None
    hidden = MAX_HIDDEN if panel.covered else panel.hidden
    return _Need(low, high, hidden + panel.missing, panel.missing > 0 or all(row.active for row in panel.rows))


def _search(need: _Need, table: TraitTable, size: int, owned: Collection[str], strangers: int,
            sure: Collection[str], left_to_look: list[float]) -> list[frozenset[str]]:
    """所有对得上的组合，没见他买过的英雄最多 strangers 个，sure 里的一定在。left_to_look[0] 是还能看几次英雄，看完就不找了。
    每一步挑“还缺人、可选的英雄最少”的羁绊，轮流试它的每个英雄，买过的先试。"""
    low, high = dict(need.low), dict(need.high)
    left_to_look[0] -= len(table.units)
    fits = [u for u, traits in table.units.items()
            if u not in sure and sum(t not in high and t not in table.loose for t in traits) <= need.hidden
            and all(high.get(t, 1) > 0 for t in traits)]
    fits.sort(key=lambda u: u not in owned)
    found: dict[frozenset[str], None] = {}      # 按找到的先后：分不出高下时取前面的，每次跑结果都一样
    chosen: list[str] = []
    extra: Counter[str] = Counter()      # 没显示的羁绊各有几个人
    left = strangers
    steps = 0

    def usable(unit: str) -> bool:
        if left <= 0 and unit not in owned:
            return False
        new = 0
        for t in table.units[unit]:
            if t in table.loose:
                continue
            if t in high:
                if high[t] <= 0:
                    return False
            else:
                # 激活的排在前面，所以没显示的一般都没激活：人数不能到第一档。
                # 看到了一定在场的不管这条：旧版本的录像里，激活要的人可能更多（见 OLD_FIRST）
                if not need.hidden_active and unit not in sure and extra[t] + 1 >= table.first.get(t, 1):
                    return False
                new += extra[t] == 0
        return new + sum(1 for v in extra.values() if v) <= need.hidden

    def put(unit: str, sign: int) -> None:
        nonlocal left
        left -= sign * (unit not in owned)
        for t in table.units[unit]:
            if t in table.loose:
                continue
            if t in high:
                low[t] -= sign
                high[t] -= sign
            else:
                extra[t] += sign

    def walk(pool: list[str]) -> None:
        nonlocal steps
        steps += 1
        left_to_look[0] -= len(pool)
        if len(found) >= MAX_SOLUTIONS or steps > MAX_STEPS or left_to_look[0] < 0:
            return
        open_traits = [t for t, v in low.items() if v > 0]
        if not open_traits:
            found[frozenset(chosen)] = None
            # 还有空位：再加上只带“没显示的羁绊”或者人数没读准的羁绊的英雄，只试买过的
            if len(chosen) < size:
                rest = [u for u in pool if u in owned]
                for i, unit in enumerate(rest):
                    if usable(unit):
                        chosen.append(unit)
                        put(unit, 1)
                        walk(rest[i + 1:])
                        put(unit, -1)
                        chosen.pop()
            return
        if len(chosen) >= size:
            return
        pool = [u for u in pool if usable(u)]
        choices = {t: [u for u in pool if t in table.units[u]] for t in open_traits}
        trait = min(open_traits, key=lambda t: (len(choices[t]) - low[t], len(choices[t])))
        if len(choices[trait]) < low[trait]:
            return
        for unit in choices[trait]:
            chosen.append(unit)
            put(unit, 1)
            pool = [u for u in pool if u != unit]
            walk(pool)
            put(unit, -1)
            chosen.pop()

    for unit in sure:
        if not usable(unit):
            return []
        chosen.append(unit)
        put(unit, 1)
    walk(fits)
    return [units for units in found if units]


def candidates(
    panel: TraitPanel, table: TraitTable, *, size: int, owned: Collection[str], emblems: Iterable[str] = (),
    weight: float = 1.0, sure: Collection[str] = (), spare: int | None = None,
) -> list[Candidate]:
    """一份羁绊栏对得上的所有组合。owned 是买过的和以前在场的英雄；从最合理的假设开始，说得通就不再放宽。

    sure 是看到头像、一定在场的，spare 是除了它们最多还有几个。它们和羁绊栏说不通时，试试假设其中一行读错了；还是不行就当没看到。"""
    emblems, sure = tuple(emblems), tuple(sure)
    if not table.quick:
        return _explain(panel, table, size, owned, emblems, weight, sure, spare, math.inf)
    key = panel, size, frozenset(owned), emblems, sure, spare
    if key not in table.known:
        if len(table.known) >= QUICK_KEPT:
            table.known.clear()
        table.known[key] = _explain(panel, table, size, owned, emblems, 1.0, sure, spare, QUICK_LOOKS)[:QUICK_OPTIONS]
    return [replace(c, weight=c.weight * weight) for c in table.known[key]]


def _explain(panel: TraitPanel, table: TraitTable, size: int, owned: Collection[str], emblems: tuple[str, ...], weight: float,
             sure: tuple[str, ...], spare: int | None, looks: float) -> list[Candidate]:
    """candidates() 真正算的那一段。looks 是最多看几次英雄。"""
    owned, left = {same for unit in (*owned, *sure) for same in table.same_name(unit)}, [looks]
    if sure:
        rows = [t for t in dict.fromkeys(table.alias.get(r.trait, r.trait) for r in panel.rows) if t not in table.loose]
        twins = [frozenset(seen) for seen in product(*(table.same_name(u) for u in dict.fromkeys(sure)))]    # 同名的头像一样
        found = [(c, seen) for seen in twins for c in _candidates(panel, table, size, owned, emblems, weight, left, seen, spare=spare)]
        fine = [c for c, seen in found if spare is None or len(c.units - seen) <= spare]
        found = [c for c, _ in found]
        if not any(len(c.emblems) <= len(emblems) for c in fine):        # 要假设戴着没见过的纹章，不如也看看是不是读错了
            found += [c for t in rows for seen in twins for c in _candidates(panel, table, size, owned, emblems, weight, left, seen, t)]
        if found:
            return found
        left = [looks]
    return _candidates(panel, table, size, owned, emblems, weight, left)


def _candidates(panel: TraitPanel, table: TraitTable, size: int, owned: Collection[str], emblems: Iterable[str], weight: float, left: list[float],
                sure: frozenset[str] = frozenset(), misread: str = "", spare: int | None = None) -> list[Candidate]:
    """misread：假设这个羁绊的数字读错了；这时不再另外假设没见过的纹章。left[0] 是还能看几次英雄。"""
    known = Counter(table.alias.get(t, t) for t in emblems)
    traits = [t for t in dict.fromkeys(table.alias.get(r.trait, r.trait) for r in panel.rows)
              if t not in table.loose and t not in table.starred and sum(t in x for x in table.units.values()) > 1]
    worn = [t for t in known.elements() if t in traits]
    found: dict[tuple[frozenset[str], tuple[str, ...]], Candidate] = {}

    def attempt(extra: Counter[str], strangers: int) -> None:
        need = _needs(panel, table, extra, misread) if left[0] > 0 else None
        if need is None:
            return
        used = tuple(sorted(extra.elements()))
        for units in _search(need, table, size + 1, owned, strangers, sure, left):
            unread = panel.covered and any(t not in need.high and t not in table.loose for u in units for t in table.units[u])
            found.setdefault((units, used), Candidate(units, used, weight * (UNREAD if unread else 1.0), agrees=not misread))

    def fits(owned_only: bool) -> bool:
        """有没有人数正好的。看到了伤害统计时，没看到的正好补上就行：带了两个同名的，不重复的英雄比人数少。"""
        return any((len(c.units) == size if spare is None else len(c.units - sure) == spare) and (not owned_only or c.units <= owned)
                   for c in found.values())

    if spare == 0 and not misread and (over := _over(panel, table, sure)) is not None:       # 都看到了，多出来的就是纹章，几枚都行
        attempt(over, 0)
        if exact := [c for c in found.values() if c.units == sure]:
            return exact

    # 先只用买过的英雄；不行再放一个、两个没见他买过的（野怪掉的、选秀拿的、海克斯给的）
    for strangers in (0, 1, 2, 9):
        for n in range(len(worn) + 1):
            attempt(Counter(worn[:n]), strangers)
            if n < len(worn):      # 见过好几个纹章时，也试只戴其中一个
                attempt(Counter([worn[n]]), strangers)
        if fits(owned_only=strangers == 0):
            break
    if misread:
        return list(found.values())
    if not fits(owned_only=True):
        # 也可能戴着没见过的纹章
        for trait in traits:
            attempt(Counter([*worn, trait]), 0)
            attempt(Counter([trait]), 1)
    if all(spare is not None and len(c.units - sure) > spare for c in found.values()):       # 一种也没有，或者都比看到的多出人来
        for pair in combinations_with_replacement(traits, 2):
            attempt(Counter(pair), 1)
    if spare is not None and not fits(owned_only=True):       # 只差一两个没看到时，三枚都没见过也数得出来
        for three in combinations_with_replacement(traits, 3):
            attempt(Counter(three), 0)
    return list(found.values())


def _over(panel: TraitPanel, table: TraitTable, units: Collection[str]) -> Counter[str] | None:
    """场上正好是这些英雄时，羁绊栏比他们自带的多出来几个：只能是纹章、海克斯给的。
    多出来的是一个人独有的羁绊，或者同一样多出太多（数字读错了），说不通，是 None。"""
    own, out = Counter(t for u in units for t in table.units[u]), Counter()
    for row in panel.rows:
        trait = table.alias.get(row.trait, row.trait)
        if trait in table.loose:
            continue
        shown = row.count or (table.first.get(trait, 1) if row.active else 1)
        if trait in table.starred:                                  # 数的是星级：一个人都没有时才看得出多了
            shown = 0 if own[trait] else -(-shown // STARS)
        if shown > own[trait]:
            if sum(trait in x for x in table.units.values()) < 2 or shown - own[trait] > SAME_EMBLEMS:
                return None
            out[trait] = shown - own[trait]
    return out


# ---- 第二步：整局前后对照 ------------------------------------------------------


def _by_copies(scale: Mapping[int, float], copies: int) -> float:
    return scale[max((k for k in scale if k <= copies), default=min(scale))]


def solve_game(clues: Sequence[Clue | None], table: TraitTable) -> list[BoardGuess | None]:
    """每回合一份线索（没看到的是 None），返回每回合最可能的棋盘；线索对不上任何组合的回合是 None。"""
    names = sorted(table.units)
    at = {u: i for i, u in enumerate(names)}
    copies = np.zeros(len(names), int)
    last = np.full(len(names), -99)
    fresh = np.zeros(len(names), bool)       # 上一个推得出来的回合以后买的
    seen: set[str] = set()
    hinted: set[str] = set()                 # 可能买过的
    known: Counter[str] = Counter()

    ahead_of = _soon(clues, table)
    steps = []                               # 每个推得出来的回合：(第几回合, 组合, 0/1 矩阵, 自身分数, 留下, 买了)
    for now, clue in enumerate(clues):
        if clue is None:
            continue
        for unit, n in clue.bought.items():
            for same in table.same_name(unit):
                if same in at:
                    copies[at[same]] += n
                    last[at[same]] = now
                    fresh[at[same]] = True
        known |= Counter(table.alias.get(t, t) for t in clue.emblems)
        for clue in _readings(clue, table):
            sure = tuple(u for u in dict.fromkeys(clue.sure) if u in at)
            maybe = {same for unit in (*clue.maybe, *sure) for same in table.same_name(unit)}
            owned = {names[i] for i in np.flatnonzero(copies)} | seen | hinted | maybe | ahead_of[now]
            found: dict[tuple[frozenset[str], tuple[str, ...]], Candidate] = {}
            for panel, weight in clue.panels:
                for c in candidates(panel, table, size=clue.size, owned=owned, emblems=known.elements(), weight=weight, sure=sure, spare=clue.spare):
                    old = found.get((c.units, c.emblems))
                    if old is None or (old.agrees, old.weight) < (c.agrees, c.weight):
                        found[c.units, c.emblems] = c
            if any(c.agrees and not _unseen(c.units, sure, table) and not _extra(c.units, clue, table) for c in found.values()):
                break
        hinted |= maybe
        if sure and all(_unseen(c.units, sure, table) or _extra(c.units, clue, table) for c in found.values()):
            # 看到的英雄和羁绊栏怎么都说不通（都看到了，还得再多一个人才对得上，也算）：只信看到的
            found[frozenset(sure), ()] = Candidate(frozenset(sure), (), 1.0, agrees=False)
        options = list(found.values())
        if not options:
            continue
        if clue.spare == 0 and (whole := [Counter(c.emblems) for c in options if c.agrees and not _unseen(c.units, sure, table) and not _extra(c.units, clue, table)]):
            known |= reduce(and_, whole)          # 一个不少都看到了，还对不上的羁绊只能是纹章、海克斯给的：以后没看全的回合也先想到它
        on = np.zeros((len(options), len(names)), np.float32)
        for row, c in enumerate(options):
            on[row, [at[u] for u in c.units]] = 1
        enter = np.empty(len(names))
        keep = np.empty(len(names))
        for i, unit in enumerate(names):
            keep[i] = _by_copies(KEEP, int(copies[i]))
            if fresh[i]:
                enter[i] = _by_copies(ENTER_NEW, int(copies[i]))
            elif copies[i]:
                enter[i] = ENTER_RECENT if now - last[i] <= RECENT_ROUNDS else ENTER_OLD
            elif unit in hinted or unit in ahead_of[now]:
                enter[i] = ENTER_MAYBE if unit in maybe else ENTER_OLD
            else:
                enter[i] = ENTER_NEVER + TOO_DEAR * max(0, table.cost[unit] - MAX_COST_AT.get(clue.size, 7))
        size = clue.size if clue.spare is None else len(sure) + clue.spare       # 不重复的英雄该有几个
        own = np.array([_size_fit(len(c.units) - size) + float(np.log(max(c.weight, 0.02)))
                        + MISSING_SURE * (_unseen(c.units, sure, table) + _extra(c.units, clue, table)) + MISREAD * (not c.agrees) for c in options])
        # 上回合在场的：这回合有没有买它；再加上“全都换下去”的几率当底数，前面 keep、enter 都是跟它比的
        more = np.where(fresh, BOUGHT_ON_BOARD, NOT_BOUGHT_ON_BOARD) - np.logaddexp(0, keep) + np.logaddexp(0, enter)
        steps.append((now, options, on, own + on @ enter, keep - enter, more, Counter(known), sure))
        # 以后的回合里，这些组合里出现过的英雄都算“有来源”
        seen |= set().union(*(c.units for c in options)) if len(options) <= 3 else set.intersection(
            *(set(c.units) for c in options))
        fresh[:] = False

    out: list[BoardGuess | None] = [None] * len(clues)
    if not steps:
        return out
    links = [_link(a, b) for a, b in zip(steps, steps[1:])]
    first = steps[0][3] + np.array([_emblem_change((), c.emblems, steps[0][6]) for c in steps[0][1]])
    ahead = [first]
    for link, step in zip(links, steps[1:]):
        ahead.append(_logsum(ahead[-1][:, None] + link, 0) + step[3])
    back = [np.zeros(len(steps[-1][1]))]
    for link, step in zip(reversed(links), reversed(steps[1:])):
        back.append(_logsum(link + (step[3] + back[-1])[None, :], 1))
    back.reverse()
    path = _best_path(first, links, [s[3] for s in steps])
    for (now, options, on, *_, sure), f, b, pick in zip(steps, ahead, back, path):
        chance = np.exp(f + b - _logsum(f + b, 0)) @ on
        best = options[pick]
        order = sorted(best.units, key=lambda u: (-table.cost.get(u, 0), u))
        seen = tuple(u for u in order if any(u in table.same_name(s) for s in sure))
        out[now] = BoardGuess(tuple(order), {u: round(float(chance[at[u]]), 3) for u in order}, best.emblems,
                              len({c.units for c in options}), seen, best.agrees and not _unseen(best.units, sure, table))
    return out


def _soon(clues: Sequence[Clue | None], table: TraitTable) -> list[set[str]]:
    """每回合：接下来几回合里，下一次看到伤害统计时在场的。没见他买过的，也可能现在就已经在场了。"""
    out: list[set[str]] = [set() for _ in clues]
    for k, clue in enumerate(clues):
        if clue is None or not clue.sure:
            later = next((c for c in clues[k + 1:k + 1 + SOON] if c is not None and c.sure), None)
            out[k] = {same for unit in (later.sure if later else ()) for same in table.same_name(unit)}
    return out


def _readings(clue: Clue, table: TraitTable) -> list[Clue]:
    """看到了伤害统计，羁绊栏里又亮着一个人独有的羁绊，他却不在统计里：先当他在场、只是头像没认出来（升级以后换了头像的萨勒芬妮），
    这样和羁绊栏还对不上，再照看到的来（羁绊栏是换人以前的）。"""
    if not clue.sure:
        return [clue]
    lit = [{table.alias.get(row.trait, row.trait) for row in panel.rows if row.active} for panel, _ in clue.panels]
    alone = Counter(t for traits in table.units.values() for t in traits if t not in table.loose)       # “合奏”名单不全，不只娑娜一个人有
    there = [u for u, traits in sorted(table.units.items()) if any(alone[t] == 1 and all(t in rows for rows in lit) for t in traits)
             and not any(same in clue.sure for same in table.same_name(u))]
    return [replace(clue, sure=(*clue.sure, *there), spare=None if clue.spare is None else max(0, clue.spare - len(there))), clue] if there else [clue]


def _unseen(units: Collection[str], sure: Iterable[str], table: TraitTable) -> int:
    """看到头像的英雄里，有几个不在 units 里。"""
    return sum(not any(same in units for same in table.same_name(u)) for u in sure)


def _extra(units: Collection[str], clue: Clue, table: TraitTable) -> int:
    """没看到头像的英雄，比还可能有的多几个。"""
    if clue.spare is None:
        return 0
    seen = {same for unit in clue.sure for same in table.same_name(unit)}
    return max(0, sum(unit not in seen for unit in units) - clue.spare)


def _size_fit(more: int) -> float:
    return TOO_MANY * more if more > 0 else TOO_FEW * -more


def _link(before, after) -> np.ndarray:
    """上一回合的每种组合 → 这一回合的每种组合，有多说得通。"""
    _, options_a, on_a, *_ = before
    _, options_b, on_b, _, stay, more, known, _ = after
    both = on_a @ on_b.T
    gone = np.rint(on_a.sum(axis=1)[:, None] - both).astype(int)
    easier = np.asarray(LEAVE_EASIER)[np.minimum(gone, len(LEAVE_EASIER) - 1)]
    score = (on_a * stay) @ on_b.T + (on_a @ more)[:, None] + easier
    kinds_a, index_a = _kinds(options_a)
    kinds_b, index_b = _kinds(options_b)
    change = np.array([[_emblem_change(a, b, known) for b in kinds_b] for a in kinds_a])
    return score + change[np.ix_(index_a, index_b)]


def _kinds(options: Sequence[Candidate]) -> tuple[list[tuple[str, ...]], list[int]]:
    kinds = list(dict.fromkeys(c.emblems for c in options))
    return kinds, [kinds.index(c.emblems) for c in options]


def _emblem_change(a: tuple[str, ...], b: tuple[str, ...], known: Counter[str]) -> float:
    was, now = Counter(a), Counter(b)
    cost = DROP_EMBLEM * sum((was - now).values())
    for trait, n in (now - was).items():
        seen = min(n, max(0, known[trait] - was[trait]))
        cost += seen * KNOWN_EMBLEM + (n - seen) * GUESSED_EMBLEM
    return cost


def _logsum(values: np.ndarray, axis: int) -> np.ndarray:
    top = values.max(axis=axis, keepdims=True)
    return np.squeeze(top, axis) + np.log(np.exp(values - top).sum(axis=axis))


def _best_path(first: np.ndarray, links: Sequence[np.ndarray], own: Sequence[np.ndarray]) -> list[int]:
    score, came = first, []
    for link, mine in zip(links, own[1:]):
        total = score[:, None] + link
        came.append(total.argmax(axis=0))
        score = total.max(axis=0) + mine
    path = [int(score.argmax())]
    for step in reversed(came):
        path.append(int(step[path[-1]]))
    return path[::-1]
