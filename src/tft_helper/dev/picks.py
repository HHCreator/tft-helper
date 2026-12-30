"""选海克斯（开发者功能）：三选一时哪张合哪条路，和每条路平时要哪些海克斯。

海克斯和走哪条路分不开，一张一张这样比：

- 先看它本身的强度档（MetaTFT 的海克斯榜）；
- 列着的几条路里，首选算足，别的比它低多少分就少算多少，最少算 OTHERS：MetaTFT 给那个阵容推荐过的、点名了那个阵容的羁绊和英雄的，加分；
  没点名的看它偏哪种路（follow.py 的 lean）：给钱、给经验、给高费棋子的合打到后期的，给刷新、给低费棋子、给装备、给战力的合追三星的；
- 点名的羁绊几条路都不玩，扣分。二阶段还没定，扣得少，说清楚选了要改走哪个阵容；
- 看现在的局面：4-2 才拿、要攒好多回合的赚不到多少；血不多了，先要马上能打的；正在连赢，要输才给的用不上。

只写档位、分类和理由，不写胜率、平均名次。不联网、不碰界面。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from tft_helper.data.augtags import ECON, GEAR, POWER
from tft_helper.data.models import Augment, Comp
from tft_helper.dev.economy import WEAK, lives
from tft_helper.dev.follow import LATE, lean, pointers, side
from tft_helper.dev.routes import MAX_AVG, Planner, Route
from tft_helper.dev.tips import Scene

TIERS = {"S": 1.2, "A": 0.8, "B": 0.4, "C": 0.0, "D": -0.4}
UNKNOWN = 0.4                 # 不在榜上的
OTHERS, FAR = 0.4, 1.5        # 不是首选的路：比首选低 FAR 分的话一点都不算，可是最少算这么多
LISTED, NAMED, LEANING = 1.5, 1.2, 1.0        # MetaTFT 给那个阵容推荐的，点名了那个阵容的，偏那种路的
STRANGE, TURNING = -1.5, -0.7                 # 点名的几条路都不玩；二阶段，还来得及改走别的
TOO_LATE, WASTED = -0.6, -1.0                 # 来不及攒了；条件凑不上
URGENT = 0.6                  # 血不多了：马上能打的加这么多，攒钱的扣这么多
LAST = (4, 2)                 # 最后一次选海克斯
STREAK = 2                    # 连着赢（输）这么多回合以上，算正在连赢（连输）
SLOW = {"持续经济", "延迟经济", "延迟装备", "延迟战力"}
MOST_NAMES = 4                # 每条路最多列几张推荐的


@dataclass(frozen=True)
class Card:
    """三选一里的一张。"""

    augment: str
    score: float
    text: str                            # 一句话：好在哪、不好在哪


@dataclass(frozen=True)
class Choice:
    """正在三选一。"""

    cards: tuple[Card, ...]              # 从左到右
    best: str
    swap: tuple[str, ...] = ()           # 可以先换掉看看的：不打算选、又还没换过

    @property
    def about(self) -> tuple[str, ...]:
        return ("海克斯", *(c.augment for c in self.cards))


class Picks:
    """照一份数据比海克斯。"""

    def __init__(self, planner: Planner) -> None:
        self.planner, self.snap = planner, planner.snap
        self.points: Mapping[str, Sequence[str]] = pointers(planner.snap)

    def look(self, s: Scene) -> Choice | None:
        """没在三选一（或者是在选装备）时是 None。"""
        choice = s.now.last.get("choice") or {}
        shown = [a for a in choice.get("cards", ()) if a in self.snap.augments]
        if choice.get("kind") != "augment" or not shown:
            return None
        cards = tuple(self.card(s, self.snap.augments[a]) for a in shown)
        best = max(cards, key=lambda c: c.score).augment
        offered = s.now.picks[-1].offered if s.now.picks and s.now.picks[-1].kind == "augment" else ()
        fresh = {slot[-1] for slot in offered if len(slot) == 1}             # 每一格只能换一次
        return Choice(cards, best, tuple(a for a in shown if a in fresh and a != best))

    def card(self, s: Scene, a: Augment) -> Card:
        score, good, bad = TIERS.get(a.tier, UNKNOWN), [], []
        for part, liked, disliked in (self._routes(s, a), self._moment(s, a)):
            score, good, bad = score + part, good + liked, bad + disliked
        return Card(a.id, round(score, 2), "；".join("，".join(x) for x in (good, bad) if x) or "几条路都能用")

    def _routes(self, s: Scene, a: Augment) -> tuple[float, list[str], list[str]]:
        """合不合列着的几条路。"""
        score, good, target, way = 0.0, [], self.points.get(a.id, ()), lean(a)
        whose = lambda routes: s.called(routes).removesuffix("都")  # noqa: E731
        late = way.value * LATE > 0
        listed, named, leaning = [], [], []
        for k, route in enumerate(s.routes):
            share, comp = 1.0 if k == 0 else min(1.0, max(OTHERS, 1 - (s.routes[0].score - route.score) / FAR)), route.comp
            if a.id in {x.id for x in comp.augments}:
                listed.append(route)
                score += LISTED * share
            if set(target) & {*comp.name_ids, *comp.units, *(t.id for t in comp.traits)}:
                named.append(route)
                score += NAMED * share
            fit = way.value * side(self.planner, comp)
            score += LEANING * share * fit
            if fit > 0:
                leaning.append(route)
        if listed:
            good.append(f"MetaTFT 给{whose(listed)}推荐的")
        if named:
            good.append(f"点名 {s.names(target)}，{s.called(named)}用得上")
        if leaning and way.why:
            good.append(f"{'、'.join(way.why)}，合{'打到后期' if late else '追三星'}的{whose(leaning)}")
        elif way.why and s.routes:
            return score, good, [f"{'、'.join(way.why)}，更合{'打到后期' if late else '追三星'}的路"]
        if target and not named and s.routes:
            comp = self._turn(target) if s.at[0] == 2 else None
            return score + (TURNING if comp else STRANGE), good, [f"要玩 {s.names(target)}：{f'选了就改走 {comp.name}' if comp else '列着的几条路都不玩'}"]
        return score, good, []

    def _turn(self, target: Sequence[str]) -> Comp | None:
        """点名的这些，哪个阵容最适合：名字里有它的里面平均名次最好的。"""
        found = [c for c in self.planner.comps if set(target) & set(c.name_ids) and c.avg <= MAX_AVG]
        return min(found, key=lambda c: c.avg, default=None)

    def _moment(self, s: Scene, a: Augment) -> tuple[float, list[str], list[str]]:
        """照现在的局面，来不来得及、等不等得起。"""
        kind, details, streak, left = (a.kinds or ("",))[0], set(a.details), s.now.streak, lives(s.now.health, s.at)
        slow, weak = bool(details & SLOW), left is not None and left <= WEAK
        if "要连败" in details and "要连胜" not in details and (weak or streak >= STREAK):
            return WASTED, [], ["血不多了，输不起" if weak else "要输了才给，现在正连赢"]
        if "要连胜" in details and "要连败" not in details and streak <= -STREAK:
            return WASTED, [], ["要赢了才给，现在正连输"]
        if weak and kind in (GEAR, POWER) and not slow:
            return URGENT, ["血不多了，先要马上能打的"], []
        if weak and kind == ECON:
            return -URGENT, [], ["血不多了，等不到它赚回来"]
        if s.at >= LAST and kind == ECON and slow:
            return TOO_LATE, [], ["现在才拿，攒不了几回合"]
        return 0.0, [], []


def wanted(planner: Planner, route: Route) -> tuple[str, tuple[str, ...]]:
    """这条路要什么样的海克斯：(给什么的, MetaTFT 推荐的几张，强的在前)。"""
    late = side(planner, route.comp) == LATE
    listed = [x.id for x in route.comp.augments if x.id in planner.snap.augments]
    return "给经验、给钱、给高费棋子的" if late else "给 D、给低费棋子的，再是给装备、给战力的", tuple(listed[:MOST_NAMES])
