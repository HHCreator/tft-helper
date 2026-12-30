"""谁和谁一起上更好（开发者功能）：lineup.py 比谁上场的时候，照搭配数据给合得来的加一点分。

数据在 data/pairs.py（tactics.tools 和 MetaTFT 的 Explorer）：两个英雄一起上、一个英雄配某档羁绊，平均名次比各自该有的还好多少。
只看临时主 C、主坦和谁合得来，输出和站场靠的是这两个人。都是打完时的棋盘，过渡的时候只当参考，所以收着用：

- 一样东西最多算好（差）MOST 名，局数少的往 0 收，少到 SMALL 局时只算一半；
- 7 级以前用低人口的那份（最后停在 5 到 7 级的），LATE_LEVEL 级起用全部的。

不联网、不碰界面。
"""

from __future__ import annotations

from typing import Mapping, Sequence

from tft_helper.data.pairs import Link, Pairs

MOST, SMALL = 0.8, 500
LATE_LEVEL = 8                # 从几级起看全部的那份
GOOD = 0.35                   # 好（差）这么多名，才值得说一句


def shrunk(link: Link | None) -> float:
    """平均好几名，正数是更好。没有数据是 0。"""
    return 0.0 if link is None else max(-MOST, min(MOST, -link.beyond)) * link.count / (link.count + SMALL)


class Bonds:
    """同一对会问几千遍，算过的记着。"""

    def __init__(self, pairs: Pairs | None = None) -> None:
        self.pairs = pairs or Pairs()
        self._known: dict[tuple, float] = {}

    def __bool__(self) -> bool:
        return bool(self.pairs)

    def mate(self, lead: str, unit: str, late: bool) -> float:
        """lead（临时主 C、主坦）和 unit 一起上，平均好几名。"""
        key = lead, unit, late
        if key not in self._known:
            self._known[key] = shrunk(self.pairs.mate(lead, unit, not late))
        return self._known[key]

    def trait(self, lead: str, trait: str, tier: int, star: int, late: bool) -> float:
        """开着这档羁绊时，lead 平均好几名。"""
        key = lead, trait, tier, min(star, 2), late
        if key not in self._known:
            self._known[key] = shrunk(self.pairs.trait(lead, trait, tier, min(star, 2), not late))
        return self._known[key]

    def total(self, leads: Sequence[str], units: Sequence[str], tiers: Mapping[str, int], stars: Mapping[str, int], late: bool) -> float:
        """这样上场，临时主 C、主坦一共好几名：和场上每个人，和开着的每档羁绊。"""
        return sum(self.mate(lead, u, late) for lead in leads if lead for u in units if u != lead) + \
            sum(self.trait(lead, t, tier, stars.get(lead, 1), late) for lead in leads if lead for t, tier in tiers.items())
