"""谁和谁一起上更好（开发者功能）：lineup.py 比谁上场的时候，也看这几个人搭不搭。

数据是 tactics.tools 的 Explorer（data/pairs.py）：两个英雄一起在场时，平均名次比各自该有的还好多少，不管最后几级。
场上每个人和别人平均好几名，加起来就是这一套搭得怎么样；它值几分写在 lineup.py。
一对最多算好（差）MOST 名，局数少的往 0 收，少到 SMALL 局时只算一半。

不联网、不碰界面。
"""

from __future__ import annotations

from itertools import combinations
from typing import Sequence

from tft_helper.data.pairs import Pairs

MOST, SMALL = 0.8, 500
GOOD = 0.35                   # 一对好这么多名，才值得说一句


class Bonds:
    """同一对会问几千遍，算过的记着。"""

    def __init__(self, pairs: Pairs | None = None) -> None:
        self.pairs = pairs or Pairs()
        self._known: dict[tuple[str, str], float] = {}

    def __bool__(self) -> bool:
        return bool(self.pairs.final)

    def pair(self, a: str, b: str) -> float:
        """这两个一起上，平均好几名，负数是不搭。没有数据是 0。"""
        found = self._known.get((a, b))
        if found is None:
            link = self.pairs.mate(a, b) or self.pairs.mate(b, a)
            found = 0.0 if link is None else max(-MOST, min(MOST, -link.beyond)) * link.count / (link.count + SMALL)
            self._known[a, b] = self._known[b, a] = found
        return found

    def total(self, units: Sequence[str]) -> float:
        """这几个人一起上，每个人和别人平均好几名，加起来。"""
        return 2 * sum(self.pair(a, b) for a, b in combinations(units, 2)) / max(1, len(units) - 1)

    def friends(self, unit: str, units: Sequence[str]) -> list[str]:
        """units 里和他最搭的，最多两个；和大家平均下来不见得好时是空的。"""
        with_ = sorted(((self.pair(unit, u), u) for u in units if u != unit), reverse=True)
        return [u for worth, u in with_[:2] if worth >= GOOD] if sum(w for w, _ in with_) > 0 else []
