"""手里的牌怎么凑够几个羁绊（开发者功能）：史密奇要场上激活 9 个以上的非单人羁绊才解锁。

wide.py 算的是一套阵容临时换哪几个最省，看的是换几个人；正在打的时候，备战席上的上场不花钱，要紧的是还得买几个、买不买得到。
所以这里从手里所有的牌里挑，还差的人越少越好；一样少时，差的那几个越容易见到越好，再是手里的谁更该留在场上。

先试一个都不用买，再试买一个、两个……有了就停。手里挑哪几个、买哪几个，所有挑法一起数羁绊；最后买的那个不用一个个加上去再数：
看哪几种羁绊只差一个人，谁一来就能开。几万种挑法几十毫秒算完。

只数羁绊，不管打不打得过：凑够那一刻换上去的人一星就行。不联网、不碰界面。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Collection, Iterable, Mapping, Sequence

import numpy as np

from tft_helper.data.snapshot import Snapshot
from tft_helper.dev.boards import combinations_of

BUYS = 4                      # 最多还差几个；再多就还早
MINE = 16                     # 手里的人太多时，只从最该留的这么多个里挑
ROWS = 60_000                 # 一次一起数这么多种挑法，再多就分几次


@dataclass(frozen=True)
class Team:
    """上哪几个就凑够了。"""

    units: tuple[str, ...]               # 手里有的在前
    buy: tuple[str, ...]                 # 其中手里没有的
    traits: tuple[str, ...]              # 开着哪些羁绊
    instead: Mapping[str, tuple[str, ...]] = field(default_factory=dict)       # 手里没有的 → 换成谁也够，容易买到的在前


class Opener:
    """照一份数据数羁绊。starred：数星级的羁绊（K/DA）。"""

    def __init__(self, snap: Snapshot, starred: Collection[str] = ()) -> None:
        self.snap = snap
        self.traits = tuple(t.id for t in snap.traits.values() if not t.unique)
        self._first = np.array([snap.traits[t].breakpoints[0] for t in self.traits], np.float32)
        self._starred = np.array([t in starred for t in self.traits])

    def _joins(self, units: Mapping[str, int]) -> np.ndarray:
        """人 × 羁绊：上了他，这个羁绊多几个人。units：英雄 → 几星。"""
        has = np.array([[t in self.snap.units[u].traits for t in self.traits] for u in units], np.float32).reshape(len(units), len(self.traits))
        return has * np.where(self._starred, np.array([*units.values()], np.float32)[:, None], 1.0) if units else has

    def _start(self, emblems: Iterable[str]) -> np.ndarray:
        start = np.zeros(len(self.traits), np.float32)
        for t in emblems:
            if t in self.traits:
                start[self.traits.index(t)] += 1
        return start

    def opened(self, units: Mapping[str, int], emblems: Iterable[str] = ()) -> tuple[str, ...]:
        """这几个人一起上，开着哪些非单人羁绊。"""
        had = self._joins(units).sum(0) + self._start(emblems)
        return tuple(t for t, n, first in zip(self.traits, had, self._first) if n >= first)

    def team(self, mine: Mapping[str, int], worth: Mapping[str, float], *, slots: int, goal: int, must: Collection[str] = (),
             emblems: Sequence[str] = (), most: int = BUYS) -> Team | None:
        """最多上 slots 个，怎么凑够 goal 个羁绊；要买 most 个以上才凑得够的是 None。

        mine：手里有谁、各几星。worth：手里的多该留在场上，没有的多容易买到（只从写了的里面买），大的好。must：一定在场上的。emblems：纹章给的羁绊。
        """
        name = self.snap.name
        fixed = [u for u in mine if u in must]
        taken = {name(u) for u in mine}                              # 换了样子的算同一个人，只能上一个
        others = sorted((u for u in mine if u not in must), key=lambda u: (-worth.get(u, 0.0), u))[:MINE]
        pool = [u for u in worth if u not in mine and name(u) not in taken]
        free = slots - len(fixed)
        if free < 0:
            return None
        base = self._joins({u: mine[u] for u in fixed}).sum(0) + self._start(emblems)
        own, more = self._joins({u: mine[u] for u in others}), self._joins(dict.fromkeys(pool, 1))
        value, price = (np.array([worth.get(u, 0.0) for u in side], np.float32) for side in (others, pool))
        same = np.array([[name(a) == name(b) for b in pool] for a in pool], bool).reshape(len(pool), len(pool))
        for buys in range(min(most, free, len(pool)) + 1):
            picks = combinations_of(len(others), min(len(others), free - buys))
            found = self._try(base + own[picks].sum(1), value[picks].sum(1), more, price, same, buys, goal)
            if found is not None:
                k, bought = found
                units, buy = (*fixed, *(others[i] for i in picks[k]), *(pool[i] for i in bought)), tuple(pool[i] for i in bought)
                stars = {u: mine.get(u, 1) for u in units}
                return Team(units, buy, self.opened(stars, emblems), {u: self._instead(stars, u, pool, worth, emblems, goal) for u in buy})
        return None

    def _instead(self, stars: Mapping[str, int], unit: str, pool: Sequence[str], worth: Mapping[str, float], emblems: Sequence[str], goal: int) -> tuple[str, ...]:
        """别的都不变，unit 换成谁也凑得够。"""
        rest = {u: n for u, n in stars.items() if u != unit}
        names = {self.snap.name(u) for u in stars}
        others = [u for u in pool if self.snap.name(u) not in names]
        had = self._joins(rest).sum(0) + self._start(emblems) + self._joins(dict.fromkeys(others, 1))
        return tuple(sorted((u for u, row in zip(others, had) if (row >= self._first).sum() >= goal), key=lambda u: (-worth[u], u)))

    def _try(self, had: np.ndarray, value: np.ndarray, more: np.ndarray, price: np.ndarray, same: np.ndarray, buys: int, goal: int) -> tuple[int, tuple[int, ...]] | None:
        """正好买 buys 个时最好的：(手里的第几种挑法, 买哪几个)。凑不够是 None。"""
        if not buys:
            good = np.flatnonzero((had >= self._first).sum(1) >= goal)
            return (int(good[value[good].argmax()]), ()) if len(good) else None
        sets = combinations_of(len(more), buys - 1)                  # 除了最后一个，买哪几个
        if buys > 2:
            sets = sets[~np.array([same[tuple(sets[:, pair].T)] for pair in np.array(np.triu_indices(buys - 1, 1)).T]).any(0)]
        added, paid = more[sets].sum(1), price[sets].sum(1)
        widest, best, out = int((more > 0).sum(1).max(initial=0)), -math.inf, None
        step = max(1, ROWS // max(1, len(sets)))
        for at in range(0, len(had), step):
            now = had[at:at + step, None] + added[None]
            opened = (now >= self._first).sum(2)
            row, which = np.nonzero(opened + widest >= goal)
            if not len(row):
                continue
            short = (now[row, which] == self._first - 1).astype(np.float32)
            score = (value[at + row] + paid[which])[:, None] + price
            score[opened[row, which][:, None] + short @ more.T < goal] = -math.inf
            if buys > 1:                                             # 一样的几个人只算一次，同一个人不能买两种样子
                score[np.arange(len(more))[None] <= sets[which].max(1)[:, None]] = -math.inf
                score[same[sets[which]].any(1)] = -math.inf
            k = int(score.argmax())
            if score.flat[k] > best:
                r, last = divmod(k, len(more))
                best, out = float(score.flat[k]), (int(at + row[r]), (*map(int, sets[which[r]]), last))
        return out
