"""同行：每张牌另外有几家在用（开发者功能）。选路、提醒都拿它算，对应 Hand.rivals。

- 点开别人的棋盘看一眼，羁绊栏就是他的（vod/foes.py）。照羁绊栏推他场上是哪几个人：和它对得上的组合通常只有几种；
  再看哪些阵容的人这个等级时也这样上，算他最后多半会用到谁。没看过的人按平时算；看过很久的，慢慢也当没看过。
- 搜了很多次却很少见到某张牌，说明有人拿着：照商店的概率，该见到几张、见到了几张，把几家再往上（往下）调一调。
- 抢的是主 C 还是主坦都算，差几名看 MetaTFT 实测的（routes.py 的 contest）：追三星的多一家同行大约差八九成名，
  找四费的只差两三成名。

不联网、不碰界面。
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from functools import cached_property
from typing import Iterable, Mapping, Sequence

import numpy as np

from tft_helper.data.models import Comp
from tft_helper.dev.routes import ODDS, POOL, RIVAL_HOLDS, Planner, slot_chance
from tft_helper.vod.board import TraitPanel, TraitTable, candidates
from tft_helper.vod.foes import Foe
from tft_helper.vod.game import Round, position

OTHERS = 7                    # 同桌另外几个人
ANYONE = 0.02                 # 走一条路的人里，谁都可能有这么多上过（也有这么多没上）：没见过的组合也算得出来
SIZE_OFF, EMBLEM = -1.0, -4.0 # 推出来的人数每多（少）一个、每要假设一枚纹章，几率（取对数）少这么多
LEVELS = (4, 7)               # 过渡阵容有几级到几级的，再高就和最后的阵容比
PASSING = 0.3                 # 现在场上有他、最后多半不用的：手里也有一两张，算这么多家
FRESH, FADES = 4, 0.15        # 看过这么多回合以内的全信；再往前，每多一回合少信这么多
LEAST = 0.5                   # 有这么大把握才说他在用谁
LEAST_DUE = 2.5               # 照概率至少该见到这么多张，见到的少才看得出来
RARE_LUCK = 0.12              # 没人抢的话，碰巧只见到这么少的机会比这还小，才说可能有人拿着


@dataclass(frozen=True)
class Guess:
    """一个别人的棋盘。"""

    foe: Foe
    on: Mapping[str, float]                     # 场上有谁 → 几成把握
    uses: Mapping[str, float]                   # 最后会用到谁 → 几成把握
    comps: tuple[tuple[Comp, float], ...]       # 多半在走哪个阵容、几成把握，把握大的在前


@dataclass(frozen=True)
class Luck:
    """搜到现在，商店里见到某张牌几张，和平时该见到几张。"""

    unit: str
    seen: int
    due: float                                  # 照平时别人拿走的张数算
    shops: int                                  # 一共看了几批

    @property
    def rare(self) -> bool:
        """见到的太少，不像只是运气差。"""
        return self.due >= LEAST_DUE and _poisson(self.due, self.seen, below=True) <= RARE_LUCK


@dataclass(frozen=True)
class Rivals:
    """这一桌的情况。"""

    guesses: tuple[Guess, ...] = ()                              # 看过的人，最近看的在前
    fresh: int = 0                                               # 其中几个是最近几回合看的
    count: Mapping[str, float] = field(default_factory=dict)     # 英雄 → 另外大约几家在用；只有平时的数可用的不写
    lucks: Mapping[str, Luck] = field(default_factory=dict)      # 搜得够多的才有

    def using(self, unit: str) -> tuple[int, int]:
        """看到的人里 (几家场上有他, 另外几家现在没有、最后多半会用到)。"""
        on = sum(g.on.get(unit, 0.0) >= LEAST for g in self.guesses)
        return on, sum(max(g.on.get(unit, 0.0), g.uses.get(unit, 0.0)) >= LEAST for g in self.guesses) - on


class Scouting:
    """照一份数据算同行。算过的羁绊栏记着。"""

    def __init__(self, planner: Planner, table: TraitTable) -> None:
        self.planner, self.table = planner, table
        self._known: dict[tuple[TraitPanel, int], Guess | None] = {}

    # ---- 别人场上是谁、走哪条路 ----

    @cached_property
    def _names(self) -> list[str]:
        return sorted(self.table.units)

    @cached_property
    def _at(self) -> dict[str, int]:
        return {u: k for k, u in enumerate(self._names)}

    @cached_property
    def _share(self) -> np.ndarray:
        """各个阵容平时多少人玩。"""
        out = np.array([c.share for c in self.planner.all], float)
        return out / (out.sum() or 1.0)

    @cached_property
    def _rates(self) -> dict[int, np.ndarray]:
        """几级 → 一行一个阵容，一列一个英雄：走它的人这时候场上有几成有他。比过渡阵容还高一级的，是最后的阵容。"""
        out = {}
        for level in range(LEVELS[0], LEVELS[1] + 2):
            rows = np.zeros((len(self.planner.all), len(self._names)))
            for k, comp in enumerate(self.planner.all):
                stats = self.planner.stats[comp.id]
                for unit, rate in ((stats.early.get(level) if level <= LEVELS[1] else None) or stats.rates).items():
                    if unit in self._at:
                        rows[k, self._at[unit]] = min(1.0, rate)
            out[level] = rows
        return out

    def guess(self, foe: Foe, size: int) -> Guess | None:
        """size 是他大约几个人：不知道他几级，拿自己的等级当，差一两个也推得出来。一种组合都对不上时是 None。"""
        key = foe.panel, size
        if key not in self._known:
            self._known[key] = self._guess(foe, size)
        found = self._known[key]
        return found and Guess(foe, found.on, found.uses, found.comps)

    def _guess(self, foe: Foe, size: int) -> Guess | None:
        names, last = self._names, LEVELS[1] + 1
        found = candidates(foe.panel, self.table, size=size, owned=names)
        if not found or not self.planner.all:
            return None
        on = np.zeros((len(found), len(names)))
        for k, c in enumerate(found):
            on[k, [self._at[u] for u in c.units]] = 1
        many = on.sum(axis=1)
        score = np.log(self._share + 1e-9) + (SIZE_OFF * np.abs(many - size) + [EMBLEM * len(c.emblems) for c in found])[:, None]
        for level in range(LEVELS[0], last + 1):
            mine = many.clip(LEVELS[0], last) == level
            if mine.any():
                rate = self._rates[level] * (1 - 2 * ANYONE) + ANYONE
                score[mine] += on[mine] @ np.log(rate / (1 - rate)).T + np.log(1 - rate).sum(axis=1)
        chance = np.exp(score - score.max())
        chance /= chance.sum()
        boards, comps = chance.sum(axis=1), chance.sum(axis=0)
        likely = np.argsort(-comps)
        return Guess(
            foe, _above(names, boards @ on), _above(names, comps @ self._rates[last]),
            tuple((self.planner.all[k], round(float(comps[k]), 3)) for k in likely[:3]))

    # ---- 一共几家 ----

    def look(self, foes: Sequence[Foe], size: int, now: str, rounds: Sequence[Round] = (), copies: Mapping[str, int] | None = None) -> Rivals:
        """这一桌每张牌几家在用。now 是现在第几回合，rounds 是到现在为止的每回合（看商店里见到过什么），copies 是手里几张。"""
        copies = copies or {}
        seen = [(g, max(0.0, 1 - FADES * max(0, _apart(f.stage, now) - FRESH))) for f in foes[:OTHERS] if (g := self.guess(f, size))]
        lucks, count = self._lucks(rounds, copies), {}
        for unit in self._watched:
            usual = min(1.0, self.planner.usually(unit) / OTHERS)       # 没看过的，每人平时有几成会用他
            each = [trust * max(g.uses.get(unit, 0.0), PASSING * g.on.get(unit, 0.0)) + (1 - trust) * usual for g, trust in seen]
            chance = _spread([*each, *[usual] * (OTHERS - len(seen))])
            if unit in lucks:
                chance = self._weighed(chance, lucks[unit], copies.get(unit, 0))
            if seen or unit in lucks:
                count[unit] = round(20 * sum(n * p for n, p in enumerate(chance))) / 20      # 差一点点的当一样，免得每看一眼都从头算一遍
        return Rivals(tuple(g for g, _ in seen), sum(_apart(g.foe.stage, now) <= FRESH for g, _ in seen), count, lucks)

    @cached_property
    def _watched(self) -> tuple[str, ...]:
        """各个阵容的关键牌：只有它们被抢了才要紧。"""
        return tuple(sorted({k.unit for c in self.planner.comps for k in self.planner.keys(c)}))

    # ---- 商店里见到的 ----

    def _lucks(self, rounds: Sequence[Round], copies: Mapping[str, int]) -> dict[str, Luck]:
        """看过的商店里，每张关键牌出现了几张，平时该出现几张。能刷出它的那几级才算。"""
        shops: Counter[int] = Counter()
        seen: Counter[str] = Counter()
        for offer in (o for r in rounds for o in r.offers if o.kind != "still" and any(o.units)):
            if level := min(max(ODDS), offer.level or 0) if (offer.level or 0) >= min(ODDS) else 0:
                shops[level] += 1
                seen.update(u for u in offer.units if u)
        if not shops:
            return {}
        due = {u: sum(n * self._per_shop(u, level, self.planner.usual[u], copies.get(u, 0)) for level, n in shops.items()) for u in self._watched}
        return {u: Luck(u, seen[u], due[u], sum(shops.values())) for u in self._watched if due[u] > 0}

    def _per_shop(self, unit: str, level: int, gone: float, have: int) -> float:
        """一批五张里平均有他几张。手里的张数按一半算：前面搜的时候还没这么多。"""
        cost = self.planner.snap.unit_cost(unit)
        return 5 * slot_chance(level, cost, POOL[cost] - gone - have / 2, self.planner.others(unit))

    def _weighed(self, chance: Sequence[float], luck: Luck, have: int) -> list[float]:
        """正好几家在用的机会，照商店里见到的张数重新掂量：见到的比该见到的少，就更像有人拿着。亲眼看到在用的不会因此变少。"""
        holds, usual = RIVAL_HOLDS[self.planner.snap.unit_cost(luck.unit)], self._per_shop(luck.unit, 7, self.planner.usual[luck.unit], have)
        weight = [p * _poisson(luck.due * self._per_shop(luck.unit, 7, n * holds, have) / usual, luck.seen) for n, p in enumerate(chance)]
        total = sum(weight)
        return [w / total for w in weight] if total > 0 else list(chance)


def _spread(chances: Iterable[float]) -> list[float]:
    """每个人有几成会用他 → 正好 0、1、2……个人在用的机会。"""
    out = [1.0]
    for p in chances:
        out = [a * (1 - p) + b * p for a, b in zip([*out, 0.0], [0.0, *out])]
    return out


def _above(names: Sequence[str], chance: np.ndarray, least: float = 0.02) -> dict[str, float]:
    return {u: round(float(p), 3) for u, p in zip(names, chance) if p >= least}


def _apart(before: str, now: str) -> int:
    """隔了几回合。"""
    return position(now) - position(before) if before else 99


def _poisson(mean: float, count: int, below: bool = False) -> float:
    """平均 mean 次时正好出现 count 次的机会；below：最多出现 count 次的机会。"""
    if mean <= 0:
        return 1.0 if count == 0 or below else 0.0
    one = lambda n: math.exp(n * math.log(mean) - mean - math.lgamma(n + 1))  # noqa: E731
    return sum(one(n) for n in range(count + 1)) if below else one(count)
