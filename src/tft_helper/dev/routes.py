"""每条路的数据、追到的概率、预计名次，和原来的选路 Planner.advise（开发者功能，默认关着）。

现在用的选路在 follow.py，也用这里的数。原来的留着对照（命令行加 --old）：先按装备留几条路，到了定阵的回合条件够才锁，不够就换；
思路来自一个讲定阵的视频，用 MetaTFT 的数据核对过，说明见 docs/ROUTES.md。不联网、不碰界面
（取数在 routes_load.py，界面在 routes_page.py，命令行在 routes_cli.py）：

1. 接得上手里装备的阵容各是一条路。强度只看一眼：平均名次差 TIE 以内当一样强。
2. 预计名次 = 阵容平时的平均名次 + 手牌带来的变化 + 同行带来的变化。
   后两项由关键牌算：追到和没追到时的平均名次差多少（MetaTFT 每个星级的平均名次），乘上追到的概率
   （按商店各费概率、牌池、手里几张、别人拿走几张、一共看几次商店，一格一格算）。
3. 同行的影响再乘一个校准系数：MetaTFT 实测的“同一个阵容撞车掉几名” ÷ 算出来的，按在几级大搜分开。
4. 到了定阵的回合就锁：和第一名差 TIE 以内的里面，挑装备更合适的。过了定阵回合还没起步的阵容不再列。
   剩下的路预计都比 MAX_AVG 差（牌不够，或者被抢光了）就不锁，说该换哪边。

预计名次只用来排先后：追到三星的人本来就可能更顺，所以它偏乐观。
"""

from __future__ import annotations

import math
import re
from collections import Counter
from copy import copy
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Mapping, Sequence

from tft_helper import itemplan
from tft_helper.data.models import Comp
from tft_helper.data.pairs import Pairs
from tft_helper.data.snapshot import Snapshot

# ---- 游戏规则：S19，Esports Tales 和 SeeMeta 两个网站一致，换赛季要改 ----
POOL = {1: 30, 2: 25, 3: 18, 4: 10, 5: 9}        # 每张牌全桌一共几份
KINDS = {1: 14, 2: 13, 3: 14, 4: 13, 5: 8}       # 同一费有几种牌，要先解锁的不算
ODDS = {                                         # 等级 → 商店每一格出各费的概率
    6: {1: .30, 2: .40, 3: .25, 4: .05, 5: 0.0},
    7: {1: .16, 2: .30, 3: .43, 4: .10, 5: .01},
    8: {1: .15, 2: .20, 3: .32, 4: .30, 5: .03},
    9: {1: .10, 2: .17, 3: .25, 4: .33, 5: .15},
}
SHOP = {2: {1: 1.0}, 3: {1: .75, 2: .25}, 4: {1: .55, 2: .30, 3: .15}, 5: {1: .45, 2: .33, 3: .20, 4: .02}, **ODDS,      # 每一级都写全的
        10: {1: .05, 2: .10, 3: .20, 4: .40, 5: .25}, 11: {1: .01, 2: .02, 3: .12, 4: .50, 5: .35}}
COPIES = {1: 1, 2: 3, 3: 9}                      # 几星要几张；四星按三星算

Round = tuple[int, int]
# 在几级大搜 → 从哪一回合开始定、最晚哪一回合。过了最晚的回合再转进来就来不及了
LOCK: dict[int, tuple[Round, Round]] = {
    6: ((3, 2), (3, 3)),
    7: ((3, 5), (4, 1)),
    8: ((4, 2), (5, 1)),
    9: ((5, 1), (9, 9)),
}

# ---- 假设 ----
MIN_SHARE = 0.008        # 选取率低于这个数的阵容不列：样本少，而且多半要特定的海克斯或装备
MAX_AVG = 4.65           # 平均名次差于这个数的阵容不列
OTHERS_GONE = 0.15       # 同费的其他牌平均被拿走多少
OPENED = 1               # 你大搜的时候，这一费平时另外解锁了几种：解锁一种，牌池里就多一种，要追的那张就少见一点
STILL_COMING = 0.6       # 你大搜的时候，别人已经拿到最后张数的几成
START = {2: 5, 3: 4, 4: 1}            # 平时开始大搜时手里几张（按费用）
PACE: dict[int, Round] = {4: (2, 2), 5: (2, 5), 6: (3, 2), 7: (3, 5), 8: (4, 2), 9: (5, 2), 10: (6, 6)}     # 没有统计的等级，当平时这回合升到
RIVAL_HOLDS = {2: 6.0, 3: 6.0, 4: 2.5}    # 一家同行这时大约拿着几张
CROWDED, MORE = 0.8, 0.5 # 一张牌另外大约有这么多家以上在用，而且比平时多这么多，算有人抢
TIE = 0.25               # 差这么多名以内当一样强（MetaTFT 一档的宽度）
MIN_FIT = 0.65           # 手里的装备至少顶得上这个阵容最想要的同样几件的这么多，才算接得上
NEAR_FIT = 0.2           # 装备多了接得上的阵容也多，比最合适的差这么多以上的不列
DOUBT = 0.5              # tactics.tools 的平均名次比 MetaTFT 差这么多的阵容，数据先不信
MAX_OVERLAP = 0.35       # 换路时，关键牌重合到这个程度的不算换
SPECIAL = ("artifact", "radiant", "emblem")      # 推荐出装里没有的几种装备，照每个阵容里带着它的人平均第几看合不合
# 特别的装备局数少，平均名次跳得厉害，要连着有多少人这么带一起看。照 MetaTFT 的数量过：在一个阵容里，带它的人比同一种别的平均多一倍的，
# 名次平常好 LIKED；带的人只有平均的四分之一以下、和一局都没有的，都当差 STRANGE；只有 FEW 局的，这样猜的和它自己的平均名次各算一半
FEW, LIKED, STRANGE = 80, 0.1, 0.3
HOLDS = 0.15             # 这件装备有这么多成在他身上，才算多半是他带
ENOUGH = 0.3             # 一件成装平均每局出这么多件的阵容，手里有它就用得上；再少就是越来越用不上
THIN = 150               # 神器让一个阵容好几名：只有这么多局的只信一半
RESCUE = 0.4             # 手里的神器让它好这么多名以上，平时没什么人玩的阵容也列
MOST_PARTS = 8           # 一个阵容里同一种散件最多数到几个
CAPPED = 8               # 从这一级起，记着最后停在这一级的人摆的是哪几个
SLOW_UNLOCK = re.compile("秒|次|伤害")      # 解锁条件里有这些的要打几回合才攒得够；别的（上几个谁、带几件装备）当回合就能凑


def parse_round(text: str) -> Round:
    """“3-5” → (3, 5)。"""
    stage, _, number = text.strip().partition("-")
    return int(stage), int(number)


def round_text(value: Round) -> str:
    return f"{value[0]}-{value[1]}"


def slot_chance(level: int, cost: int, left: float, others: int = 0) -> float:
    """在 level 级，商店的一格正好出某张 cost 费的牌的概率；left 是牌池里它还剩几张，others 是同费的别的牌有几种（0 = 没写，按平时）。"""
    left, others = max(0.0, left), others or KINDS[cost] - 1 + OPENED
    return SHOP[level].get(cost, 0.0) * left / (others * POOL[cost] * (1 - OTHERS_GONE) + left)


@lru_cache(maxsize=None)
def hit_chance(level: int, cost: int, need: int, shops: int, have: int, gone: float, others: int = 0) -> float:
    """在 level 级看 shops 次商店，把一张 cost 费的牌从 have 张凑到 need 张的概率；gone 是别人拿走的张数，others 见 slot_chance。"""
    if have >= need:
        return 1.0
    more = [slot_chance(level, cost, POOL[cost] - gone - have - k, others) for k in range(need - have)]      # 已经又买到 k 张时，下一格还是它的概率
    got = [1.0] + [0.0] * (need - have)          # got[k]：又买到 k 张的概率
    for _ in range(shops * 5):                   # 一次商店 5 格
        for k in range(need - have - 1, -1, -1):
            move = got[k] * more[k]
            got[k] -= move
            got[k + 1] += move
    return got[-1]


# ---------------------------------------------------------------------------
# 数据
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class KeyUnit:
    """一张关键牌：多数人追到三星的二费、三费，或者多数人到两星的四费。"""

    unit: str
    cost: int
    need: int          # 要几张
    weight: float      # 主 C 算两份
    hit: float         # 追到时的平均名次
    miss: float        # 没追到时的平均名次


@dataclass(frozen=True)
class Worn:
    """一件神器（光明装备、纹章）在一个阵容里怎么样。"""

    better: float                                        # 比带同一种别的平均好几名，负数是差
    holders: tuple[str, ...]                             # 多半谁带，最常带的在前
    count: int = 0                                       # 几局
    avg: float = 0.0                                     # 这几局平均第几


@dataclass(frozen=True)
class Capped:
    """打到某一级时，最后场上是哪几个人的一套。"""

    units: tuple[str, ...]
    count: int                                           # 几局
    place: float                                         # 平均第几


@dataclass(frozen=True)
class CompStats:
    """一个阵容的详情（comp_details 接口）里选路要用的数。"""

    stars: dict[str, dict[int, tuple[float, float]]]     # 英雄 → {几星: (比例, 平均名次)}
    rates: dict[str, float]                              # 英雄 → 出场率
    items: Counter[str]                                  # 成装 → 平均每局几件（通用装备不算）
    rolls: dict[int, float]                              # 等级 → 平均花钱搜几次
    versus: dict[str, float]                             # 同桌多一家某个阵容时，平均名次变化多少
    tables: dict[int, int]                               # 一局里有几家玩这个阵容 → 局数（versus 用的那批局）
    early: dict[int, dict[str, float]] = field(default_factory=dict)      # 几级 → 这时候场上的英雄 → 出场率（每级最常见的十套过渡阵容合起来）
    levels: dict[int, Round] = field(default_factory=dict)                # 几级 → 平时哪回合升到
    gear: dict[str, Worn] = field(default_factory=dict)                   # 神器、光明装备、纹章 → 带着它怎么样
    made: Counter[str] = field(default_factory=Counter)                   # 成装 → 平均每局几件，通用装备也算，光明的算普通的
    capped: dict[int, tuple[Capped, ...]] = field(default_factory=dict)   # 几级（CAPPED 起）→ 最后停在这一级的人摆的，常见的在前

    @property
    def boards(self) -> int:
        """那批局里一共有几盘是这个阵容。"""
        return sum(n * games for n, games in self.tables.items())

    @property
    def presence(self) -> float:
        """那批局里有多少局桌上有人玩这个阵容。"""
        games = sum(self.tables.values())
        return 1 - self.tables.get(0, 0) / games if games else 0.0


def parse_stats(raw: Mapping[str, Any], snap: Snapshot, generic: Mapping[str, str]) -> CompStats | None:
    """整理 comp_details 的原始数据；没有英雄或搜牌数据时是 None。"""
    res = raw.get("results") or {}
    stars: dict[str, dict[int, tuple[float, float]]] = {}
    rates: dict[str, float] = {}
    for row in res.get("unit_stats") or []:
        unit = row.get("unit")
        if unit:
            rates[unit] = float(row.get("pcnt") or 0)
            stars[unit] = {int(t["tier"]): (float(t.get("pcnt") or 0), float(t.get("avg") or 0)) for t in row.get("tiers") or [] if t.get("tier")}
    made: Counter[str] = Counter()
    items: Counter[str] = Counter()
    for row in res.get("itemNames") or []:
        item = snap.items.get(row.get("itemNames") or "")
        if item is not None and item.kind == "craftable" and item.id not in generic:
            items[item.id] += float(row.get("pcnt") or 0)
        plain = snap.items.get(itemplan.ordinary(row.get("itemNames") or ""))
        if plain is not None and plain.kind == "craftable":
            made[plain.id] += float(row.get("pcnt") or 0)
    early: dict[int, dict[str, float]] = {}
    for level, rows in (res.get("early_options") or {}).items():
        boards = [(str(row.get("unit_list") or "").split("&"), int(row.get("count") or 0)) for row in rows]
        seen: Counter[str] = Counter()
        for units, count in boards:
            seen.update(dict.fromkeys(filter(None, units), count))
        if total := sum(count for _, count in boards):
            early[int(level)] = {unit: count / total for unit, count in seen.items()}
    levels = {int(row["level"]): (int(row["stage"]), int(row["round"])) for row in res.get("levels") or [] if row.get("stage") and row.get("round")}
    rerolls = {int(k): v for k, v in (res.get("rerolls") or {}).items() if str(k).isdigit()}
    games = max((int(v.get("matches") or 0) for v in rerolls.values()), default=0)
    if not stars or not games:
        return None
    return CompStats(
        stars, rates, items,
        rolls={k: max(0.0, float(v.get("rerolls") or 0)) / games for k, v in rerolls.items()},
        versus={str(x["against"]): float(x["place_change"]) for x in res.get("counters") or [] if x.get("place_change") is not None},
        tables={int(float(k)): int(v) for k, v in (res.get("players") or {}).items()},
        early=early,
        levels=levels,
        gear=_gear(res.get("itemNames") or [], snap),
        made=made,
        capped={int(level): _capped(rows) for level, rows in (res.get("options") or {}).items() if int(level) >= CAPPED and rows},
    )


def _capped(rows: Sequence[Mapping[str, Any]]) -> tuple[Capped, ...]:
    """同样几个人、纹章不一样的合成一套。"""
    same: dict[tuple[str, ...], list[tuple[int, float]]] = {}
    for row in rows:
        units, count = tuple(sorted(filter(None, str(row.get("units_list") or "").split("&")))), int(row.get("count") or 0)
        if units and count:
            same.setdefault(units, []).append((count, float(row.get("avg") or 0)))
    found = [(units, sum(n for n, _ in seen), seen) for units, seen in same.items()]
    return tuple(Capped(units, n, sum(a * b for a, b in seen) / n) for units, n, seen in sorted(found, key=lambda x: (-x[1], x[0])))


def _gear(rows: Sequence[Mapping[str, Any]], snap: Snapshot) -> dict[str, Worn]:
    """每件神器、光明装备、纹章，和这个阵容里同一种别的比，平均好几名。"""
    found: dict[str, list[tuple[str, int, float, tuple[str, ...]]]] = {}
    for row in rows:
        item, count = snap.items.get(row.get("itemNames") or ""), int(row.get("count") or 0)
        if item is not None and item.kind in SPECIAL and count:
            holders = tuple(str(h["units"]) for h in row.get("units") or [] if h.get("units") in snap.units and float(h.get("item_pick") or 0) >= HOLDS)
            found.setdefault(item.kind, []).append((item.id, count, float(row.get("avg") or 0), holders))
    out = {}
    for same in found.values():
        total = sum(count for _, count, _, _ in same)
        usual = sum(count * avg for _, count, avg, _ in same) / total
        for item, count, avg, holders in same:
            guess = max(-STRANGE, LIKED * (min(3.0, math.log2(count * len(same) / total)) - 1))
            out[item] = Worn((count * (usual - avg) + FEW * guess) / (count + FEW), holders, count, avg)
    return out


@dataclass(frozen=True)
class Hand:
    """手里的局面。没填的按平时的情况算。"""

    built: Mapping[str, int] = field(default_factory=dict)       # 合好的装备 → 件数
    parts: Mapping[str, int] = field(default_factory=dict)       # 散件 → 个数
    copies: Mapping[str, int] | None = None                      # 英雄 → 几张；None 是没填，填了以后没写的二费三费算 0 张
    rivals: Mapping[str, float] = field(default_factory=dict)    # 英雄 → 另外几家在用；没写的按平时几家算
    now: Round = (3, 2)
    sealed: frozenset[str] = frozenset()                         # 知道还没解锁的英雄；看录像时填，小窗和命令行只提醒要解锁
    # 下面这些只有 follow.py 看
    on: frozenset[str] = frozenset()                             # 场上有谁
    augments: frozenset[str] = frozenset()                       # 选了哪些海克斯
    toward: frozenset[str] = frozenset()                         # 拿到的海克斯、纹章指着的羁绊和英雄
    led: frozenset[str] = frozenset()                            # 其中二阶段就拿到的指着的：多半一直跟到最后

    @property
    def empty(self) -> bool:
        return not any(self.built.values()) and not any(self.parts.values())


@dataclass(frozen=True)
class KeyState:
    """一张关键牌在这局里的情况。"""

    key: KeyUnit
    have: int          # 开始大搜时手里大约几张
    gone: float        # 别人拿走几张
    chance: float      # 追到的概率


@dataclass(frozen=True)
class Route:
    """一条路。"""

    comp: Comp
    level: int                               # 在几级大搜
    place: float                             # 预计名次
    cards: float                             # 手牌带来的变化
    crowd: float                             # 同行带来的变化
    items: tuple[tuple[str, float], ...]     # 定方向的装备（合好的、现在能合的）→ 这个阵容里的出场率
    fit: float                               # 它们顶得上这个阵容最想要的同样几件的几成
    keys: tuple[KeyState, ...]
    ready: bool                              # 到定阵的回合了
    score: float = 0.0                       # follow.py 打的分
    clues: tuple[float, ...] = ()            # follow.py 看的每样东西（follow.FACTORS）各是多少

    @property
    def use(self) -> float:
        """用得上几件：预计名次差不多时，用得上多的更合适。"""
        return sum(min(1.0, rate) for _, rate in self.items)

    @property
    def lock_at(self) -> Round:
        """从哪一回合开始定。"""
        return LOCK[self.level][0]


@dataclass(frozen=True)
class Advice:
    routes: tuple[Route, ...]        # 手里的东西最指着它的在前；原来的选路是预计名次好的在前
    pick: Route | None               # 现在最该走的那条
    doubted: tuple[Comp, ...]        # 接得上、但两家网站的数据对不上，所以没列
    sealed: tuple[Comp, ...] = ()    # 接得上、定阵的回合也到了，但主要英雄还没解锁，来不及了，所以没列
    ranked: tuple[tuple[Comp, float], ...] = ()      # 还走得了的每条路各几分（follow.py），没列出来的也在

    @property
    def worth(self) -> bool:
        """首选划不划算：手牌、同行算进去以后，预计名次比能列进来的最差的阵容还差，就不划算。"""
        return self.pick is not None and self.pick.place <= MAX_AVG

    @property
    def lock(self) -> Route | None:
        """该锁的那条；还没到它定阵的回合，或者没有划算的路时是 None。"""
        return self.pick if self.worth and self.pick.ready else None

    @property
    def units(self) -> tuple[KeyUnit, ...]:
        """这几条路的关键牌（不重复），费用低的在前。"""
        keys = {s.key.unit: s.key for r in self.routes for s in r.keys}
        return tuple(sorted(keys.values(), key=lambda k: (k.cost, k.unit)))


# ---------------------------------------------------------------------------
# 选路
# ---------------------------------------------------------------------------

class Planner:
    def __init__(self, snap: Snapshot, details: Mapping[str, Mapping[str, Any]], gaps: Mapping[str, float] | None = None, pairs: Pairs | None = None) -> None:
        """details：阵容 id → comp_details 接口的原始数据；gaps：阵容 id → tactics.tools 的平均名次减 MetaTFT 的；
        pairs：谁和谁一起上更好（lineup.py 用）。"""
        self.snap = snap
        self.gaps = dict(gaps or {})
        self.pairs = pairs or Pairs()
        self.generic = itemplan.generic_items(snap)
        self.telling = {i.id for i in snap.items.values() if i.kind == "craftable"} - set(self.generic)       # 看得出该走哪个阵容的
        self.stats: dict[str, CompStats] = {}
        for comp in snap.visible_comps():
            stats = parse_stats(details[comp.id], snap, self.generic) if comp.id in details else None
            if stats is not None:
                self.stats[comp.id] = stats
        self.all = [c for c in snap.visible_comps() if c.id in self.stats]
        self._mains = {c.id: itemplan.main_units(snap, c, self.generic) for c in self.all}      # (主 C, 主坦)
        self._keys = {c.id: self._find_keys(c) for c in self.all}
        self.comps = [c for c in self.all if c.share >= MIN_SHARE and self._keys[c.id]]
        self.effects = itemplan.effects(snap)                 # 成装 → 破甲、破魔抗、重伤，这些不叠加
        self._bonus = self._usual_bonus()                     # 有一件神器（光明装备、纹章）平时就会好几名
        self.recipes = {tuple(sorted(i.composition)): i.id for i in snap.items.values() if i.kind in ("craftable", "emblem") and len(i.composition) == 2}
        self._takes: dict[tuple[str, str], tuple[float, ...]] = {}
        self._needs: dict[str, tuple[itemplan.Need, ...]] = {}
        # 平时你大搜的时候，同桌另外 7 家一共拿走几张
        self.usual: Counter[str] = Counter()
        for c in self.all:
            for unit in self.stats[c.id].rates:
                self.usual[unit] += 7 * c.share * self.held(c, unit) * STILL_COMING
        self.scale = self._calibrate()

    def paired(self, pairs: Pairs) -> Planner:
        """别的不变，换一份搭配数据。"""
        other = copy(self)
        other.pairs = pairs
        return other

    # ---- 一个阵容的情况 ----

    def name(self, ident: str) -> str:
        """提醒里怎么叫：英雄用短名字，装备、羁绊用本名。"""
        return self.snap.short_name(ident) if ident in self.snap.units else self.snap.name(ident)

    def keys(self, comp: Comp) -> tuple[KeyUnit, ...]:
        return self._keys.get(comp.id, ())

    def carry(self, comp: Comp) -> KeyUnit | None:
        """主 C 那张关键牌；主 C 不用追（比如五费）时是 None。"""
        return next((k for k in self.keys(comp) if k.weight > 1), None)

    def suits(self, comp: Comp, item: str) -> float:
        """这件神器（光明装备、纹章）带在这个阵容里，比带同一种别的平均好几名，负数是不合。"""
        worn = self.stats[comp.id].gear.get(item)
        return worn.better if worn else -STRANGE

    def holder(self, comp: Comp, item: str) -> str:
        """这个阵容里多半谁带它，说不准是空。"""
        worn = self.stats[comp.id].gear.get(item)
        return next(iter(worn.holders), "") if worn else ""

    def _usual_bonus(self) -> dict[str, float]:
        total, better = Counter(), Counter()
        for comp in self.all:
            for item, worn in self.stats[comp.id].gear.items():
                kind = self.snap.items[item].kind
                total[kind] += worn.count
                better[kind] += worn.count * (comp.avg - worn.avg)
        return {kind: better[kind] / n for kind, n in total.items() if n}

    def lift(self, comp: Comp, item: str) -> float:
        """手里有这件神器（光明装备、纹章），这个阵容比它平时好几名：局数少的打个折，再去掉多一件装备本来就会好的那一点。没什么人带的是负的。

        和 suits 不一样：suits 是在这个阵容里比哪件神器更好，这里是有了这件神器，阵容本身强了多少。"""
        worn, usual = self.stats[comp.id].gear.get(item), self._bonus.get(self.snap.items[item].kind, 0.0)
        return ((comp.avg - worn.avg) * worn.count / (worn.count + THIN) if worn else 0.0) - usual

    def lifted(self, comp: Comp, hand: Hand) -> float:
        """手里的神器、光明装备里，让这个阵容好得最多的那件好几名；都不帮忙是 0。"""
        return max((0.0, *(self.lift(comp, i) for i, n in hand.built.items() if n and i in self.snap.items and self.snap.items[i].kind in ("artifact", "radiant"))))

    def within(self, hand: Hand) -> list[Comp]:
        """能走的阵容：平时玩的人够多的，加上手里正好有它要的神器、一下子强很多的冷门。"""
        return self.comps + [c for c in self.all if c.share < MIN_SHARE and self._keys[c.id] and self.lifted(c, hand) >= RESCUE]

    def use(self, comp: Comp, item: str, copy: int = 0) -> float:
        """这件成装（光明的算普通的）在这个阵容里用不用得上，0 到 1。copy：前面已经有几件一样的。"""
        return min(1.0, max(0.0, self.stats[comp.id].made[itemplan.ordinary(item)] - copy) / ENOUGH)

    def wasted(self, comp: Comp, built: Mapping[str, int]) -> list[tuple[str, float]]:
        """合好的成装里，这个阵容用不上的：[(装备, 有几成用不上)]，最用不上的在前。"""
        items = self.snap.items
        mine = Counter(i for i, n in built.items() for _ in range(n) if itemplan.ordinary(i) in items and items[itemplan.ordinary(i)].kind == "craftable")
        rows = [(i, 1 - self.use(comp, i, k)) for i, n in mine.items() for k in range(n)]
        return sorted((x for x in rows if x[1] > 0), key=lambda x: (-x[1], x[0]))

    def having(self, comp: Comp, effect: str) -> float:
        """走这个阵容的人，有几成出了带这种效果（破甲、破魔抗、重伤）的装备。"""
        return min(1.0, sum(n for i, n in self.stats[comp.id].made.items() if self.effects.get(i) == effect))

    def needs(self, comp: Comp) -> tuple[itemplan.Need, ...]:
        """这个阵容想要的成装，主 C、主坦推荐出装里的在前（itemplan.comp_needs）。"""
        if comp.id not in self._needs:
            self._needs[comp.id] = tuple(itemplan.comp_needs(self.snap, comp, self.generic))
        return self._needs[comp.id]

    def takes(self, comp: Comp, part: str) -> tuple[float, ...]:
        """这个阵容最后的成装，用得上 1 个、2 个……这种散件的机会各多大。照每件平均每局出几件算，当作互不相干。"""
        key = comp.id, part
        if key not in self._takes:
            count = [1.0] + [0.0] * MOST_PARTS                        # 用了几个 → 机会
            for item, rate in self.stats[comp.id].made.items():
                uses = self.snap.items[item].composition.count(part)
                while uses and rate > 0:
                    chance, rate, was = min(1.0, rate), rate - 1, count
                    count = [(1 - chance) * x for x in was]
                    for n, x in enumerate(was):
                        count[min(MOST_PARTS, n + uses)] += chance * x
            self._takes[key] = tuple(sum(count[n:]) for n in range(1, MOST_PARTS + 1))
        return self._takes[key]

    def tank(self, comp: Comp) -> str:
        """主坦；看不出是空。"""
        return self._mains.get(comp.id, ("", ""))[1]

    def main(self, comp: Comp) -> tuple[str, ...]:
        """少了就不是这个阵容的英雄：名字里的和主 C。"""
        carry = self.carry(comp)
        return tuple(dict.fromkeys((*(u for u in comp.name_ids if u in self.snap.units), *([carry.unit] if carry else ()))))

    def locked(self, comp: Comp) -> tuple[str, ...]:
        """主要英雄和关键牌里要先解锁的：没解锁就不会出现在商店里。"""
        return tuple(u for u in dict.fromkeys((*self.main(comp), *(k.unit for k in self.keys(comp)))) if self.snap.units[u].unlockable)

    def slow(self, unit: str) -> bool:
        """解锁条件要打几回合才攒得够，到了定阵的回合才开始就来不及。"""
        return bool(SLOW_UNLOCK.search(self.snap.units[unit].unlock))

    def level(self, comp: Comp) -> int:
        """在几级大搜。"""
        rolls = self.stats[comp.id].rolls
        return max(LOCK, key=lambda lv: rolls.get(lv, 0))

    def pace(self, comp: Comp) -> dict[int, Round]:
        """走这条路的人平时哪回合升到几级。"""
        return PACE | self.stats[comp.id].levels

    def shops(self, comp: Comp) -> tuple[int, int]:
        """(按几级的概率算, 大搜期间一共看几次商店)：平均花钱搜的次数，加上每回合自动刷新的。"""
        rolls, level = self.stats[comp.id].rolls, self.level(comp)
        if level <= 7:
            return level, round((rolls.get(level, 0) + rolls.get(level + 1, 0) / 2 + 10) / 5) * 5
        return 8, round((rolls.get(8, 0) + rolls.get(9, 0) + 8) / 5) * 5

    def held(self, comp: Comp, unit: str) -> float:
        """玩这个阵容的一家，最后平均拿走这张牌几张。"""
        stats = self.stats[comp.id]
        return stats.rates.get(unit, 0.0) * sum(COPIES.get(star, 9) * p for star, (p, _) in stats.stars.get(unit, {}).items())

    def users(self, unit: str) -> float:
        """平时同桌另外有几家在用这张牌。"""
        return 7 * sum(c.share * self.stats[c.id].rates.get(unit, 0.0) for c in self.all)

    def others(self, unit: str, opened: int = OPENED) -> int:
        """牌池里和它同费的别的牌有几种。opened：另外解锁了几种，没写按平时。"""
        info = self.snap.units[unit]
        return KINDS[info.cost] - (not info.unlockable) + opened

    def _find_keys(self, comp: Comp) -> tuple[KeyUnit, ...]:
        stats, level = self.stats[comp.id], self.level(comp)
        carry, _ = self._mains[comp.id]
        out = []
        for unit, rate in stats.rates.items():
            cost = self.snap.unit_cost(unit)
            if rate < 0.6 or cost not in ((2, 3) if level <= 7 else (4,)):
                continue
            goal = 3 if cost < 4 else 2
            hit = [v for star, v in stats.stars[unit].items() if star >= goal]
            miss = [v for star, v in stats.stars[unit].items() if star < goal]
            if stats.stars[unit].get(goal, (0.0, 0.0))[0] < 0.5:
                continue
            good = sum(p * avg for p, avg in hit) / sum(p for p, _ in hit)
            missed = sum(p for p, _ in miss)
            bad = sum(p * avg for p, avg in miss) / missed if missed else good + 2
            out.append(KeyUnit(unit, cost, COPIES[goal], 2.0 if unit == carry else 1.0, good, bad))
        return tuple(sorted(out, key=lambda k: -k.weight))

    # ---- 算名次 ----

    def _model(self, comp: Comp, copies: Mapping[str, int] | None = None, gone: Mapping[str, float] | None = None) -> tuple[float, tuple[KeyState, ...]]:
        """按关键牌算的名次（只用来取差值），和每张关键牌的情况。没给的按平时。"""
        level, shops = self.shops(comp)
        states = []
        for key in self.keys(comp):
            have = (copies or {}).get(key.unit, START[key.cost])
            taken = (gone or {}).get(key.unit, self.usual[key.unit])
            states.append(KeyState(key, have, taken, hit_chance(level, key.cost, key.need, shops, have, round(taken, 2), self.others(key.unit))))
        weights = sum(s.key.weight for s in states)
        place = sum(s.key.weight * (s.chance * s.key.hit + (1 - s.chance) * s.key.miss) for s in states) / weights
        return place, tuple(states)

    def rival_cost(self, comp: Comp, rival: Comp) -> float:
        """同桌多一家 rival 时，按关键牌算 comp 掉几名（还没校准）。"""
        gone = {k.unit: self.usual[k.unit] + self.held(rival, k.unit) * STILL_COMING for k in self.keys(comp)}
        return self._model(comp, gone=gone)[0] - self._model(comp)[0]

    def _calibrate(self) -> dict[int, float]:
        out = dict.fromkeys(LOCK, 1.0)
        for level in LOCK:
            pairs = [(self.stats[c.id].versus[c.id], self.rival_cost(c, c)) for c in self.comps
                     if self.level(c) == level and c.avg <= MAX_AVG and c.id in self.stats[c.id].versus]
            computed = sum(ours for _, ours in pairs)
            if computed > 0:
                out[level] = sum(real for real, _ in pairs) / computed
        return out

    def overlap(self, a: Comp, b: Comp) -> float:
        """a 的关键牌有多少会被 b 拿走，0~1。"""
        keys = self.keys(a)
        return sum(k.weight * min(1.0, self.held(b, k.unit) / k.need) for k in keys) / sum(k.weight for k in keys) if keys else 0.0

    def items(self, comp: Comp, hand: Hand) -> tuple[tuple[str, float], ...]:
        """能定方向的装备和它在这个阵容里的出场率：合好的成装（光明版算普通的），加上散件现在能合出的关键装备。

        通用装备谁都要，纹章和神器哪个阵容都出得少，看不出方向，都不算。"""
        rates = self.stats[comp.id].items
        built = {itemplan.ordinary(i): None for i, n in hand.built.items() if n}
        mine = [i for i in built if i in self.telling]
        if any(hand.parts.values()):
            plan = itemplan.plan_comp(self.snap, comp, hand.parts, hand.built, self.generic, self.effects)
            mine += [need.item for need in plan.craft if need.key]
        return tuple((i, rates[i]) for i in mine)

    def fit(self, comp: Comp, items: Sequence[tuple[str, float]]) -> float:
        """这几件装备顶得上这个阵容最想要的同样几件的几成。

        不能直接看平均出场率：再合适的阵容，第五件、第六件也只有三四成的人出，那样手里装备越多越像哪条路都接不上。"""
        ideal = sorted((min(1.0, rate) for rate in self.stats[comp.id].items.values()), reverse=True)[:len(items)]
        return sum(min(1.0, rate) for _, rate in items) / sum(ideal) if sum(ideal) else 0.0

    def usual_keys(self, comp: Comp) -> tuple[KeyState, ...]:
        """平时（起步张数、同行都按平常）每张关键牌追到的概率。"""
        return self._model(comp)[1]

    # ---- 给建议 ----

    def advise(self, hand: Hand, top: int = 0) -> Advice:
        """手里的局面能走哪几条路。top 限制列几条（0 = 全部），首选和牌已经够起步的那条一定在里面。"""
        routes, doubted, sealed = [], [], []
        for comp in self.comps:
            if comp.avg > MAX_AVG:
                continue
            items = self.items(comp, hand)
            fit = self.fit(comp, items)
            if fit < MIN_FIT:
                continue
            start, latest = LOCK[self.level(comp)]
            if hand.now > latest and not self.started(comp, hand):
                continue
            if self.gaps.get(comp.id, 0.0) >= DOUBT:
                doubted.append(comp)
                continue
            if hand.now >= start and self._sealed(comp, hand):
                sealed.append(comp)
                continue
            routes.append(self.route(comp, hand, items, fit, ready=hand.now >= start))
        best = max((r.fit for r in routes), default=0.0)
        routes = sorted((r for r in routes if r.fit >= best - NEAR_FIT), key=lambda r: r.place)
        near = [r for r in routes if r.place <= routes[0].place + TIE]
        # 装备合适度差一成以内的不分高下，还是挑预计名次好的
        enough = max((r.use - 0.1 * len(r.items) for r in near), default=0.0)
        pick = next((r for r in near if r.use >= enough), None)
        if top:
            # 首选、已经在追三星的一定留下：手里牌最多的那条不划算时，也要看得到为什么
            first = sorted(routes, key=lambda r: (r is not pick, r.level > 7 or not self.started(r.comp, hand)))
            routes = sorted(first[:top], key=lambda r: r.place)
        return Advice(tuple(routes), pick, tuple(doubted), tuple(sealed))

    def _sealed(self, comp: Comp, hand: Hand) -> bool:
        """主要英雄还没解锁，这回合也凑不出条件：商店里不会有，搜也搜不到。"""
        return any(u in hand.sealed and self.slow(u) for u in self.main(comp))

    def started(self, comp: Comp, hand: Hand) -> bool:
        """已经在走这条路：主 C 的张数到了平时起步的数。"""
        carry = self.carry(comp)
        return carry is not None and (hand.copies or {}).get(carry.unit, 0) >= START[carry.cost]

    def route(self, comp: Comp, hand: Hand, items: tuple[tuple[str, float], ...], fit: float, *, ready: bool) -> Route:
        keys = self.keys(comp)
        copies = None
        if hand.copies is not None:
            copies = {}
            for k in keys:
                if k.cost >= 4:
                    copies[k.unit] = hand.copies.get(k.unit, START[k.cost])   # 8 级才找得到，没写就按平时
                else:
                    copies[k.unit] = hand.copies.get(k.unit, 0) + (not ready)   # 到大搜前多半还会来 1 张
        gone = self._gone(comp, hand)
        usual, mine = self._model(comp)[0], self._model(comp, copies)[0]
        now, states = self._model(comp, copies, gone)
        level = self.level(comp)
        cards, crowd = mine - usual, (now - mine) * self.scale[level]
        return Route(comp, level, comp.avg + cards + crowd, cards, crowd, items, fit, states, ready)

    def usually(self, unit: str) -> float:
        """平时同桌另外有几家在用他。"""
        return self.usual[unit] / RIVAL_HOLDS[self.snap.unit_cost(unit)]

    def crowded(self, hand: Hand) -> frozenset[str]:
        """有人抢的牌：在用的比平时多。谁都用的主坦，平时就有一家左右，不算。"""
        return frozenset(u for u, n in hand.rivals.items() if n >= max(CROWDED, self.usually(u) + MORE))

    def _gone(self, comp: Comp, hand: Hand) -> dict[str, float]:
        """关键牌各被别人拿走几张。"""
        return {k.unit: hand.rivals[k.unit] * RIVAL_HOLDS[k.cost] if k.unit in hand.rivals else self.usual[k.unit] for k in self.keys(comp)}

    def contest(self, comp: Comp, hand: Hand) -> float:
        """同行让这个阵容差几名，和平时比：没人抢是负的。主 C、主坦这些关键牌都算。

        手里还没几张时按平时起步的张数算：不然没牌的时候反正都追不到，看不出抢不抢；已经有很多张了，才不怕抢：
        一张牌一共就那么多份，自己拿得多，别人就拿得少。"""
        keys = self.keys(comp)
        if not any(k.unit in hand.rivals for k in keys):
            return 0.0
        copies = {k.unit: max(START[k.cost], (hand.copies or {}).get(k.unit, 0)) for k in keys}
        rest = {k.unit: max(0.0, POOL[k.cost] - copies[k.unit]) / (POOL[k.cost] - START[k.cost]) for k in keys}
        taken, usual = self._gone(comp, hand), {k.unit: self.usual[k.unit] for k in keys}
        now, before = (self._model(comp, copies, {u: n * rest[u] for u, n in gone.items()})[0] for gone in (taken, usual))
        return (now - before) * self.scale[self.level(comp)]

    def fallbacks(self, advice: Advice, count: int = 2) -> list[Comp]:
        """首选走不成时换谁：先从接得上手里装备的路里挑关键牌不重、定阵不更早的，没有再看 switch_to（还没解锁、来不及的不算）。"""
        if advice.pick is None:
            return []
        comp, level = advice.pick.comp, advice.pick.level
        found = [r.comp for r in advice.routes
                 if r.comp is not comp and r.level >= level and self.overlap(comp, r.comp) < MAX_OVERLAP]
        return (found or [c for _, c in self.switch_to(comp) if c not in advice.sealed])[:count]

    def headline(self, advice: Advice, hand: Hand) -> str:
        """一两句话的结论。"""
        pick = advice.pick
        if pick is None:
            if hand.empty:
                return "先写上手里的装备，才排得出路。"
            if not any(self.items(c, hand) for c in self.comps):
                return "手里还没有能定方向的装备（肉装、重伤这些通用装备不算），先合过渡装保血。"
            return "没有强阵容接得上手里这些装备。"
        if advice.worth:
            text = (f"{round_text(pick.lock_at)} 到了，锁 {pick.comp.name}。" if pick.ready
                    else f"先按 {pick.comp.name} 走，{round_text(pick.lock_at)} 再定。")
            spare, words = self.fallbacks(advice), "走不成就换"
        else:
            text = (f"接得上手里装备的路都不划算，最好的 {pick.comp.name} 也只有 {pick.place:.1f} 名"
                    f"（{'有人抢' if pick.crowd > pick.cards else '牌不够'}）。")
            spare = [c for _, c in self.switch_to(pick.comp)][:2]
            words = ("先别锁，" if pick.ready else "") + "可以改看"
        if spare:
            text += f"{words} {'、'.join(c.name for c in spare)}。"
        return text

    def switch_to(self, comp: Comp) -> list[tuple[float, Comp]]:
        """走不成时换谁 [(前两件核心装备还用得上几成, 阵容)]：关键牌不重，定阵不比它早，用得上多的在前。"""
        first_two = [i for i, _ in self.stats[comp.id].items.most_common(2)]
        out = []
        for other in self.comps:
            if (other is comp or other.avg > MAX_AVG or self.gaps.get(other.id, 0.0) >= DOUBT
                    or self.level(other) < self.level(comp) or self.overlap(comp, other) >= MAX_OVERLAP):
                continue
            rates = self.stats[other.id].items
            out.append((sum(min(1.0, rates[i]) for i in first_two) / 2, other))
        return sorted(out, key=lambda x: -x[0])

    def start_copies(self, comp: Comp, fallback: float = 4.35) -> tuple[KeyUnit, tuple[int | None, ...]] | None:
        """主 C 起步张数：没人抢、一家、两家在抢时，手里有几张才不比换路（fallback 名）差；None 是有几张都不够。"""
        key = self.carry(comp)
        if key is None:
            return None
        level, shops = self.shops(comp)
        enough = (key.miss - fallback) / (key.miss - key.hit)

        def least(rivals: int) -> int | None:
            gone = rivals * RIVAL_HOLDS[key.cost]
            return next((h for h in range(key.need) if hit_chance(level, key.cost, key.need, shops, h, gone, self.others(key.unit)) >= enough), None)

        return key, tuple(least(n) for n in (0, 1, 2))


def strong_comps(planner: Planner, max_avg: float = 4.55) -> list[tuple[float, Comp]]:
    """做路线卡的阵容 [(综合名次, 阵容)]：两家网站都有数据，综合名次在 max_avg 以内，好的在前。"""
    rows = [(c.avg + planner.gaps[c.id] / 2, c) for c in planner.comps if c.id in planner.gaps]
    return sorted((x for x in rows if x[0] <= max_avg), key=lambda x: x[0])


@dataclass(frozen=True)
class Clash:
    """同桌多一家某个阵容时，平均名次变化多少：实测的和算的。"""

    overlap: float      # 关键牌重合多少
    real: float
    ours: float
    boards: float       # 实测大约用了几盘
    same: bool          # 是不是同一个阵容


def check_pairs(planner: Planner) -> list[Clash]:
    out = []
    for a in planner.comps:
        stats = planner.stats[a.id]
        for b in planner.comps:
            if b.id in stats.versus:
                ours = planner.rival_cost(a, b) * planner.scale[planner.level(a)]
                out.append(Clash(planner.overlap(a, b), stats.versus[b.id], ours, stats.boards * planner.stats[b.id].presence, a is b))
    return out
