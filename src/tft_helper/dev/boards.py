"""手里的牌里挑几个上场，所有挑法一起算分（开发者功能）。

每样东西值几分、换一个人要花多少，写在 lineup.py。这里只把它们折成几张表（Sheet），几千套阵容一次算完，几毫秒：
一套一套地用 Python 算要几秒，对局里等不起。一行是一套阵容，一列是一个人，上场的是 1。

不联网、不碰界面。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import cached_property, lru_cache
from itertools import chain, combinations
from typing import Sequence

import numpy as np

MOST = 20_000                 # 一次最多比这么多套：人太多时，单独换上去都不划算的先不试
CROWD = 15                    # 一种羁绊最多数到几个人


@lru_cache(maxsize=24)
def combinations_of(n: int, k: int) -> np.ndarray:
    """n 个里挑 k 个的所有挑法，一行是那 k 个的号码。"""
    count = math.comb(n, k)
    return np.fromiter(chain.from_iterable(combinations(range(n), k)), np.int64, count * k).reshape(count, k)


@dataclass(frozen=True, eq=False)
class Sheet:
    """能上场的这几个人，和他们凑在一起值几分。"""

    units: tuple[str, ...]
    own: np.ndarray           # 每个人自己值几分
    joins: np.ndarray         # 人 × 羁绊：上了他，这个羁绊多几个人
    start: np.ndarray         # 每个羁绊已经有几个：纹章给的
    value: np.ndarray         # 羁绊 × 有几个人（0 到 CROWD）：值几分
    pairs: np.ndarray         # 人 × 人：这两个一起上，平均好几名
    bond: float               # 每个人和别人平均每好一名算几分
    sides: np.ndarray         # 人 × 2：是不是前排、是不是后排
    least: tuple[float, float]                   # 至少几成是前排、几成是后排
    short: float              # 前排（后排）每少一个扣几分

    @cached_property
    def index(self) -> dict[str, int]:
        return {u: k for k, u in enumerate(self.units)}

    def rows(self, *boards: Sequence[str]) -> np.ndarray:
        """几套阵容写成表。"""
        out = np.zeros((len(boards), len(self.units)))
        for k, board in enumerate(boards):
            out[k, [self.index[u] for u in board]] = 1
        return out

    def names(self, row: np.ndarray) -> tuple[str, ...]:
        return tuple(u for u, on in zip(self.units, row) if on)

    def every(self, size: int, must: Sequence[str] = (), never: Sequence[str] = ()) -> np.ndarray:
        """所有 size 个人的阵容。must：一定在场上的；never：不上的。凑不出来的是空表。"""
        rest = [k for k, u in enumerate(self.units) if u not in must and u not in never]
        more = size - len(must)
        if not 0 <= more <= len(rest):
            return np.zeros((0, len(self.units)))
        picked = np.asarray(rest, np.int64)[combinations_of(len(rest), more)]
        out = np.zeros((len(picked), len(self.units)))
        out[:, [self.index[u] for u in must]] = 1
        out[np.arange(len(picked))[:, None], picked] = 1
        return out

    def people(self, boards: np.ndarray, trait: int) -> np.ndarray:
        """每一套里第 trait 个羁绊有几个人。"""
        return self._had(boards)[:, trait]

    def score(self, boards: np.ndarray) -> np.ndarray:
        """每一套几分。"""
        size, had = boards.sum(1), self._had(boards)
        total = boards @ self.own + self.value[np.arange(len(self.start)), had].sum(1)
        if self.bond:
            total += self.bond * ((boards @ self.pairs) * boards).sum(1) / np.maximum(1, size - 1)
        return total - self._lacking(size, boards @ self.sides)

    def joined(self, boards: np.ndarray, units: Sequence[str]) -> np.ndarray:
        """每一套再加上一个人以后几分：一列是 units 里的一个，已经在场上的是负无穷。"""
        size, had, sides, near = boards.sum(1) + 1, self._had(boards), boards @ self.sides, boards @ self.pairs
        total = boards @ self.own + self.value[np.arange(len(self.start)), had].sum(1)
        together = (near * boards).sum(1)
        out = np.empty((len(boards), len(units)))
        for column, unit in enumerate(units):
            k = self.index[unit]
            mine = total + self.own[k]
            for t in np.flatnonzero(self.joins[k]):
                row = self.value[t]
                mine += row[np.minimum(had[:, t] + int(self.joins[k, t]), CROWD)] - row[had[:, t]]
            if self.bond:
                mine += self.bond * (together + 2 * near[:, k]) / np.maximum(1, size - 1)
            out[:, column] = np.where(boards[:, k] > 0, -np.inf, mine - self._lacking(size, sides + self.sides[k]))
        return out

    def _had(self, boards: np.ndarray) -> np.ndarray:
        """每个羁绊几个人。"""
        return np.minimum(np.rint(boards @ self.joins + self.start).astype(np.int64), CROWD)

    def _lacking(self, size: np.ndarray, sides: np.ndarray) -> np.ndarray:
        """前后排差得太多扣的分。"""
        need = np.ceil(np.outer(size, self.least) - 1e-9)
        return self.short * np.maximum(0, need - sides).sum(1)
